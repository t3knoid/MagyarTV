"""Read-ahead segment cache for the HLS proxy.

Players stay a few segments behind the live edge (hls.js starts 3 back). When the proxy
hands a player a live media playlist, a *watcher* starts following that playlist upstream
and downloads each new segment as soon as it appears. By the time the player asks for a
segment, it is usually already in memory, so a short slow patch upstream is absorbed by
that head start instead of stalling playback. Every download is shared: several devices
watching one channel, or a player catching up with the read-ahead, cost one upstream
fetch.

This smooths a connection that is fast enough on average. It cannot rescue one that is
too slow on average; nothing can (see `magyartv discover`'s speed check).

Bounded on purpose: entries expire after a minute or so, total size is capped, a watcher
stops when no player has asked for its playlist for a while, only the newest few segments
of a playlist are read ahead, on-demand (VOD) playlists aren't read ahead at all, and
oversized responses fall back to plain pass-through.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import urljoin

import httpx

log = logging.getLogger(__name__)

READ_AHEAD = 4  # on first sight of a playlist, fetch only its newest few segments
PARALLEL = 2  # concurrent segment downloads per watched playlist
MIN_TTL = 60.0  # seconds a segment stays cached (longer for long segments)
MAX_ENTRY_BYTES = 64 * 1024 * 1024  # bigger responses are passed through, not cached
_TARGET = re.compile(r"#EXT-X-TARGETDURATION:\s*([\d.]+)")


class TooLarge(Exception):
    """The response is too big to cache; the caller should pass it through instead."""


class UpstreamError(Exception):
    def __init__(self, status: int):
        super().__init__(f"upstream returned {status}")
        self.status = status


@dataclass
class Cached:
    data: bytes
    content_type: str | None
    expires: float


@dataclass
class _Watcher:
    channel_id: str
    url: str
    headers: dict[str, str]
    last_seen: float
    target: float = 6.0
    seen: set[str] = field(default_factory=set)  # segment URLs already scheduled
    tasks: set[asyncio.Task] = field(default_factory=set)
    sem: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(PARALLEL))
    task: asyncio.Task | None = None


def _segments(text: str, base_url: str) -> list[str]:
    return [
        urljoin(base_url, ln.strip())
        for ln in text.splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]


def _target(text: str, default: float = 6.0) -> float:
    m = _TARGET.search(text)
    try:
        return max(float(m.group(1)), 1.0) if m else default
    except ValueError:
        return default


class SegmentCache:
    def __init__(
        self,
        client: httpx.AsyncClient,
        max_bytes: int,
        *,
        idle_timeout: float = 30.0,
        poll_interval: float | None = None,  # default: half the target duration
        now: Callable[[], float] = time.monotonic,
    ):
        self.client = client
        self.max_bytes = max_bytes
        self.idle_timeout = idle_timeout
        self.poll_interval = poll_interval
        self._now = now
        self._entries: OrderedDict[str, Cached] = OrderedDict()
        self._bytes = 0
        self._inflight: dict[str, asyncio.Task[Cached]] = {}
        self._watchers: dict[str, _Watcher] = {}
        self.hits = self.misses = self.joined = self.prefetched = 0

    @property
    def enabled(self) -> bool:
        return self.max_bytes > 0

    # --- cache -----------------------------------------------------------------------------

    async def fetch(self, url: str, headers: dict[str, str], ttl: float = MIN_TTL) -> Cached:
        """Return the response for ``url`` from memory, an in-flight download, or upstream.

        Raises UpstreamError for an HTTP error status, TooLarge for a response that should
        be passed through, and httpx.HTTPError for network failures.
        """
        if hit := self._lookup(url):
            self.hits += 1
            return hit
        task = self._inflight.get(url)
        if task is None:
            self.misses += 1
            task = self._start(url, headers, ttl)
        else:
            self.joined += 1
        # shield: a player that disconnects mustn't cancel a download others are waiting on
        return await asyncio.shield(task)

    def _lookup(self, url: str) -> Cached | None:
        entry = self._entries.get(url)
        if entry is None:
            return None
        if entry.expires <= self._now():
            self._drop(url)
            return None
        self._entries.move_to_end(url)
        return entry

    def _start(self, url: str, headers: dict[str, str], ttl: float) -> asyncio.Task[Cached]:
        task = asyncio.create_task(self._download(url, headers, ttl))
        self._inflight[url] = task

        def done(t: asyncio.Task) -> None:
            self._inflight.pop(url, None)
            if not t.cancelled():
                t.exception()  # retrieved here so a failed prefetch isn't logged as unhandled

        task.add_done_callback(done)
        return task

    async def _download(self, url: str, headers: dict[str, str], ttl: float) -> Cached:
        req = self.client.build_request("GET", url, headers=headers)
        r = await self.client.send(req, stream=True, follow_redirects=True)
        try:
            if r.status_code >= 400:
                raise UpstreamError(r.status_code)
            length = int(r.headers.get("content-length") or 0)
            if length > MAX_ENTRY_BYTES:
                raise TooLarge(url)
            buf = bytearray()
            async for chunk in r.aiter_bytes():
                buf += chunk
                if len(buf) > MAX_ENTRY_BYTES:
                    raise TooLarge(url)
        finally:
            await r.aclose()
        entry = Cached(bytes(buf), r.headers.get("content-type"), self._now() + ttl)
        self._store(url, entry)
        return entry

    def _store(self, url: str, entry: Cached) -> None:
        if url in self._entries:
            self._drop(url)
        self._entries[url] = entry
        self._bytes += len(entry.data)
        now = self._now()
        for key in [k for k, e in self._entries.items() if e.expires <= now]:
            self._drop(key)
        while self._bytes > self.max_bytes and len(self._entries) > 1:
            self._drop(next(iter(self._entries)))  # least recently used

    def _drop(self, url: str) -> None:
        entry = self._entries.pop(url, None)
        if entry:
            self._bytes -= len(entry.data)

    # --- read-ahead ------------------------------------------------------------------------

    def watch(self, channel_id: str, url: str, headers: dict[str, str], text: str, base: str):
        """Call whenever the proxy hands a player the media playlist ``url``.

        Starts (or keeps alive) a watcher that follows the playlist upstream and downloads
        new segments ahead of the player. ``text`` is the playlist just fetched and
        ``base`` its final URL (for resolving relative segment URIs).
        """
        if not self.enabled or "#EXT-X-ENDLIST" in text:
            return  # disabled, or on-demand: don't download a whole film in advance
        w = self._watchers.get(url)
        if w is None:
            w = _Watcher(channel_id, url, dict(headers), self._now())
            self._watchers[url] = w
            w.task = asyncio.create_task(self._follow(w))
            log.debug("read-ahead started for %s", channel_id)
        w.last_seen = self._now()
        w.headers = dict(headers)
        self._schedule(w, text, base)

    def _schedule(self, w: _Watcher, text: str, base: str) -> None:
        w.target = _target(text, w.target)
        current = _segments(text, base)
        if not w.seen:  # first look: skip the back catalogue, players start near the end
            w.seen.update(current[:-READ_AHEAD])
        for seg in current:
            if seg in w.seen:
                continue
            w.seen.add(seg)
            if seg in self._entries or seg in self._inflight:
                continue
            task = asyncio.create_task(self._prefetch(w, seg))
            w.tasks.add(task)
            task.add_done_callback(w.tasks.discard)
        w.seen &= set(current)  # forget segments that left the playlist

    async def _prefetch(self, w: _Watcher, url: str) -> None:
        async with w.sem:  # FIFO, so segments download in playlist order
            if url in self._entries:
                return
            try:
                await self.fetch(url, w.headers, ttl=max(MIN_TTL, 6 * w.target))
                self.prefetched += 1
            except Exception as e:  # the player's own request will surface real errors
                log.debug("read-ahead of %s failed: %s", url, e)

    async def _follow(self, w: _Watcher) -> None:
        failures = 0
        try:
            while True:
                interval = self.poll_interval or min(max(w.target / 2, 1.0), 10.0)
                await asyncio.sleep(interval)
                if self._now() - w.last_seen > max(self.idle_timeout, 3 * w.target):
                    break  # no player is watching any more
                try:
                    r = await self.client.get(w.url, headers=w.headers, follow_redirects=True)
                except httpx.HTTPError as e:
                    log.debug("read-ahead poll of %s failed: %s", w.channel_id, e)
                    continue
                if r.status_code >= 400:
                    failures += 1
                    if failures >= 3:
                        break  # upstream URL expired; the next player request restarts it
                    continue
                failures = 0
                self._schedule(w, r.text, str(r.url))
        finally:
            self._watchers.pop(w.url, None)
            for t in list(w.tasks):
                t.cancel()
            log.debug("read-ahead stopped for %s", w.channel_id)

    # --- lifecycle and stats ---------------------------------------------------------------

    async def close(self) -> None:
        tasks = [w.task for w in self._watchers.values() if w.task]
        tasks += [t for w in self._watchers.values() for t in w.tasks]
        tasks += list(self._inflight.values())
        for t in tasks:
            t.cancel()
        for t in tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await t
        self._entries.clear()
        self._bytes = 0

    def stats(self) -> dict:
        return {
            "enabled": self.enabled,
            "segments": len(self._entries),
            "mb": round(self._bytes / 1024 / 1024, 1),  # same unit as segment_cache_mb
            "max_mb": round(self.max_bytes / 1024 / 1024),
            "watching": sorted({w.channel_id for w in self._watchers.values()}),
            "hits": self.hits,
            "misses": self.misses,
            "joined": self.joined,
            "prefetched": self.prefetched,
        }
