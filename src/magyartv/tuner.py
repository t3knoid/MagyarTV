"""Live channels as continuous MPEG-TS, for clients that expect a tuner (HDHomeRun emulation).

Plex and friends read a plain transport stream from a tuner rather than HLS. Each tuned
channel runs one ffmpeg that reads the channel's best variant and copies it, without
re-encoding, to stdout. The stream ends when the client disconnects.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections import deque
from collections.abc import AsyncIterator

from .config import Settings
from .recordings import ffmpeg_input
from .resolver import Resolver

log = logging.getLogger(__name__)

CHUNK = 64 * 1024
FIRST_BYTES_TIMEOUT = 30.0  # ffmpeg has to fetch a playlist and a segment first


class TunerBusy(Exception):
    pass


class TuneFailed(Exception):
    pass


class Tuner:
    def __init__(self, resolver: Resolver, settings: Settings):
        self.resolver = resolver
        self.settings = settings
        self.active: dict[int, Tuned] = {}  # by ffmpeg pid
        self._starting = 0

    def _cmd(self, urls: list[str], headers: dict[str, str]) -> list[str]:
        return [*ffmpeg_input(self.settings, urls, headers), "-c", "copy", "-f", "mpegts", "pipe:1"]

    async def open(self, channel_id: str) -> Tuned:
        """Start the channel; returns it once ffmpeg has produced its first bytes.

        Raises ``UnknownChannel``, ``SourceError``, ``TunerBusy`` (all tuners in use) or
        ``TuneFailed`` (ffmpeg produced nothing). A cached stream URL that fails is
        re-resolved once, since upstream URLs expire.
        """
        if len(self.active) + self._starting >= self.settings.hdhr_tuners:
            raise TunerBusy(f"all {self.settings.hdhr_tuners} tuners are in use")
        self._starting += 1
        try:
            return await self._start(channel_id)
        finally:
            self._starting -= 1

    async def shutdown(self) -> None:
        for tuned in list(self.active.values()):
            await tuned.close()

    async def _start(self, channel_id: str) -> Tuned:
        error = ""
        for force in (False, True):
            urls, headers = await self.resolver.ffmpeg_inputs(channel_id, force=force)
            proc = await asyncio.create_subprocess_exec(
                *self._cmd(urls, headers),
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stderr: deque[bytes] = deque(maxlen=20)
            drain = asyncio.create_task(_drain(proc.stderr, stderr))
            try:
                first = await asyncio.wait_for(proc.stdout.read(CHUNK), FIRST_BYTES_TIMEOUT)
            except TimeoutError:
                first = b""
            if first:
                tuned = self.active[proc.pid] = Tuned(self, proc, first, drain, channel_id)
                log.info("tuner: %s started (pid %s)", channel_id, proc.pid)
                return tuned
            await _stop(proc)
            await drain
            error = b"".join(stderr).decode(errors="replace").strip()[-500:] or "no data"
            self.resolver.invalidate(channel_id)
        raise TuneFailed(error)


class Tuned:
    """One running channel: iterate ``body()`` for the bytes; ``close()`` stops ffmpeg.

    ``close`` runs when the body ends and again as the response's background task, so
    ffmpeg stops even if the client goes away before the body is first read.
    """

    def __init__(self, tuner: Tuner, proc, first: bytes, drain: asyncio.Task, cid: str):
        self.tuner, self.proc, self.first, self.drain, self.channel_id = (
            tuner,
            proc,
            first,
            drain,
            cid,
        )
        self.closed = False

    async def body(self) -> AsyncIterator[bytes]:
        try:
            yield self.first
            while chunk := await self.proc.stdout.read(CHUNK):
                yield chunk
        finally:
            await self.close()

    async def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        self.tuner.active.pop(self.proc.pid, None)
        await _stop(self.proc)
        self.drain.cancel()
        log.info("tuner: %s stopped (pid %s)", self.channel_id, self.proc.pid)


async def _drain(stream: asyncio.StreamReader | None, keep: deque[bytes]) -> None:
    """Read ffmpeg's stderr so it never blocks on a full pipe; keep the tail for errors."""
    if stream is None:
        return
    while line := await stream.readline():
        keep.append(line)


async def _stop(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is not None:
        return
    with contextlib.suppress(ProcessLookupError):
        proc.terminate()
    try:
        await asyncio.wait_for(proc.wait(), timeout=5)
    except TimeoutError:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        await proc.wait()
