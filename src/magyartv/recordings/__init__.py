"""Scheduled recording with ffmpeg (stream copy, no re-encode)."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import shutil
from datetime import datetime
from pathlib import Path

from ..config import Settings
from ..db import Database
from ..resolver import Resolver
from .schedule import active_slot

log = logging.getLogger(__name__)


def ffmpeg_input(settings: Settings, urls: list[str], headers: dict[str, str]) -> list[str]:
    """ffmpeg reading a channel (see ``Resolver.ffmpeg_inputs``) with the headers it needs,
    up to and including the ``-map`` options: video, then audio.

    Two URLs are a video variant and its separate audio rendition. ``-copyts`` keeps their
    own timestamps, which come from the same clock; without it ffmpeg shifts each input to
    start at zero and the sound drifts from the picture by up to a segment.
    """
    cmd = [settings.ffmpeg_path, "-hide_banner", "-loglevel", "warning", "-nostdin"]
    for url in urls:
        cmd += ["-user_agent", settings.user_agent]
        if headers:
            cmd += ["-headers", "".join(f"{k}: {v}\r\n" for k, v in headers.items())]
        cmd += ["-i", url]
    if len(urls) > 1:
        return [*cmd, "-copyts", "-map", "0:v", "-map", "1:a"]
    return [*cmd, "-map", "0:v?", "-map", "0:a?"]


def _now() -> datetime:
    return datetime.now().astimezone()


def _safe(text: str) -> str:
    return re.sub(r"[^\w.-]+", "_", text, flags=re.UNICODE).strip("_")[:80] or "recording"


class Recorder:
    def __init__(self, db: Database, resolver: Resolver, settings: Settings):
        self.db = db
        self.resolver = resolver
        self.settings = settings
        self._procs: dict[int, asyncio.subprocess.Process] = {}
        self._tasks: set[asyncio.Task] = set()
        self._stop = asyncio.Event()

    def ffmpeg_available(self) -> bool:
        """True if ffmpeg_path names an executable on PATH or is a full path to one.

        Checked on every call (cheap): ffmpeg placed at the configured path is seen without a
        restart, but changes to PATH or MAGYARTV_FFMPEG_PATH need one.
        """
        return shutil.which(self.settings.ffmpeg_path) is not None

    # --- lifecycle -------------------------------------------------------------------------

    async def run_scheduler(self) -> None:
        # Anything left "recording" from a previous process died with it.
        self.db.execute(
            "UPDATE recordings SET status='failed', error='interrupted by restart' "
            "WHERE status='recording'"
        )
        while not self._stop.is_set():
            try:
                await self.tick()
            except Exception:  # keep the loop alive whatever happens
                log.exception("scheduler tick failed")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(
                    self._stop.wait(), timeout=self.settings.scheduler_interval_seconds
                )

    async def shutdown(self) -> None:
        self._stop.set()
        for rec_id in list(self._procs):
            await self.cancel(rec_id)

    # --- scheduling ------------------------------------------------------------------------

    async def tick(self, now: datetime | None = None) -> list[int]:
        now = now or _now()
        started = []
        for s in self.db.query("SELECT * FROM schedules WHERE enabled = 1"):
            slot = active_slot(s["start_time"], s["duration_s"], s["weekdays"], now)
            if slot is None or s["last_run"] == slot.start.isoformat():
                continue
            remaining = slot.remaining(now)
            if remaining < 10:
                continue
            self.db.execute(
                "UPDATE schedules SET last_run = ?, enabled = CASE WHEN weekdays = 0 THEN 0 "
                "ELSE enabled END WHERE id = ?",
                (slot.start.isoformat(), s["id"]),
            )
            rec_id = await self.start(s["channel_id"], remaining, s["title"], schedule_id=s["id"])
            started.append(rec_id)
        return started

    # --- recording -------------------------------------------------------------------------

    def _ffmpeg_cmd(
        self, urls: list[str], headers: dict[str, str], seconds: int, out: Path
    ) -> list[str]:
        return [
            *ffmpeg_input(self.settings, urls, headers),
            *["-t", str(seconds), "-c", "copy", "-f", "mpegts", str(out)],
        ]

    async def start(
        self, channel_id: str, seconds: int, title: str = "", schedule_id: int | None = None
    ) -> int:
        channel = self.resolver.channel(channel_id)
        started = _now()
        name = f"{started:%Y%m%d-%H%M}_{_safe(channel.name)}"
        if title:
            name += f"_{_safe(title)}"
        out = self.settings.recordings_path / f"{name}.ts"
        out.parent.mkdir(parents=True, exist_ok=True)
        rec_id = self.db.execute(
            "INSERT INTO recordings (schedule_id, channel_id, title, started_at, path, status) "
            "VALUES (?, ?, ?, ?, ?, 'recording')",
            (schedule_id, channel_id, title, started.isoformat(), str(out)),
        )
        task = asyncio.create_task(self._run(rec_id, channel_id, seconds, out))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return rec_id

    async def _run(self, rec_id: int, channel_id: str, seconds: int, out: Path) -> None:
        status, error = "failed", None
        try:
            urls, headers = await self.resolver.ffmpeg_inputs(channel_id, force=True)
            proc = await asyncio.create_subprocess_exec(
                *self._ffmpeg_cmd(urls, headers, seconds, out),
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
            )
            self._procs[rec_id] = proc
            _, stderr = await proc.communicate()
            if proc.returncode == 0:
                status = "done"
            elif proc.returncode is not None and proc.returncode < 0:
                status = "cancelled"
            else:
                error = stderr.decode(errors="replace")[-500:].strip() or f"exit {proc.returncode}"
        except Exception as e:
            error = str(e)
            log.exception("recording %s failed", rec_id)
        finally:
            self._procs.pop(rec_id, None)
            if status == "failed" and out.exists() and out.stat().st_size > 0:
                status = "done"  # partial file is still useful; keep the error text
            self.db.execute(
                "UPDATE recordings SET ended_at = ?, error = ?,"
                " status = CASE WHEN status = 'cancelled' THEN status ELSE ? END WHERE id = ?",
                (_now().isoformat(), error, status, rec_id),
            )

    async def cancel(self, rec_id: int) -> bool:
        proc = self._procs.get(rec_id)
        if proc is None:
            return False
        self.db.execute("UPDATE recordings SET status='cancelled' WHERE id = ?", (rec_id,))
        proc.terminate()
        try:
            await asyncio.wait_for(proc.wait(), timeout=10)
        except TimeoutError:
            proc.kill()
        return True
