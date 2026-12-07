"""Stream availability: is each channel's playlist reachable right now?

A check resolves the channel and fetches its playlist, a few KB. That catches dead
servers, timeouts, geo-blocks and expired pages without downloading any video.
``run`` checks every enabled channel on a timer; the proxy also reports what it sees
while people watch (``record``), so a channel that just failed or recovered shows up
without waiting for the next round.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime

import httpx

from .channels import ChannelRegistry
from .hls import max_height
from .resolver import Resolver, UnknownChannel
from .sources import SourceError

log = logging.getLogger(__name__)


@dataclass
class Health:
    ok: bool
    detail: str | None = None  # why it failed
    checked_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def as_dict(self) -> dict:
        return {
            "status": "ok" if self.ok else "down",
            "detail": self.detail,
            "checked_at": self.checked_at.isoformat(),
        }


UNKNOWN = {"status": "unknown", "detail": None, "checked_at": None}


def playlist_problem(text: str) -> str | None:
    """Why a playlist can't be played, or None if it looks playable.

    A playable playlist lists qualities (master) or segments (media). Some servers keep
    answering with a bare ``#EXTM3U`` header when the channel is off air or gone.
    """
    if "#EXTM3U" not in text[:1024]:
        return "not an HLS playlist"
    if "#EXT-X-STREAM-INF" not in text and "#EXTINF" not in text:
        return "empty playlist (no qualities or segments)"
    return None


class HealthChecker:
    def __init__(
        self,
        registry: ChannelRegistry,
        resolver: Resolver,
        client: httpx.AsyncClient,
        *,
        timeout: float = 8.0,
        concurrency: int = 8,
    ):
        self.registry = registry
        self.resolver = resolver
        self.client = client
        self.timeout = timeout
        self._sem = asyncio.Semaphore(concurrency)
        self._status: dict[str, Health] = {}
        self._height: dict[str, int] = {}  # best picture height a master playlist listed
        self.last_round: datetime | None = None

    def get(self, channel_id: str) -> dict:
        h = self._status.get(channel_id)
        return h.as_dict() if h else dict(UNKNOWN)

    def summary(self) -> dict:
        ids = [c.id for c in self.registry.all()]
        known = [self._status[i] for i in ids if i in self._status]
        return {
            "ok": sum(h.ok for h in known),
            "down": sum(not h.ok for h in known),
            "unknown": len(ids) - len(known),
            "last_round": self.last_round.isoformat() if self.last_round else None,
        }

    def record(self, channel_id: str, ok: bool, detail: str | None = None) -> None:
        """Note what the proxy just saw. Logs only when the status changes."""
        before = self._status.get(channel_id)
        self._status[channel_id] = Health(ok, None if ok else detail)
        if before is None or before.ok != ok:
            log.info(
                "%s is %s%s", channel_id, "up" if ok else "down", f": {detail}" if detail else ""
            )

    def forget(self, channel_id: str) -> None:
        self._status.pop(channel_id, None)
        self._height.pop(channel_id, None)

    def height(self, channel_id: str) -> int | None:
        return self._height.get(channel_id)

    def note_playlist(self, channel_id: str, text: str) -> None:
        """Remember the best resolution a channel's master playlist offers."""
        if (h := max_height(text)) is not None:
            self._height[channel_id] = h

    async def check(self, channel_id: str) -> dict:
        """Check one channel now and return its status."""
        async with self._sem:
            ok, detail = await self._probe(channel_id)
        if ok is not None:
            self.record(channel_id, ok, detail)
        return self.get(channel_id)

    async def _probe(self, channel_id: str) -> tuple[bool | None, str | None]:
        start = time.monotonic()
        try:
            stream = await self.resolver.resolve(channel_id)
            r = await self.client.get(
                stream.url, headers=stream.headers, follow_redirects=True, timeout=self.timeout
            )
        except UnknownChannel:
            return None, None
        except SourceError as e:
            return False, f"could not resolve: {e}"
        except httpx.TimeoutException:
            return False, f"no answer within {self.timeout:g} s"
        except httpx.HTTPError as e:
            return False, str(e) or type(e).__name__
        if r.status_code in (401, 403, 404, 410):
            self.resolver.invalidate(channel_id)  # maybe just an expired URL; re-resolve next time
        if not r.is_success:
            return False, f"upstream returned {r.status_code}"
        if problem := playlist_problem(r.text):
            return False, problem
        self.note_playlist(channel_id, r.text)
        log.debug("%s ok in %.0f ms", channel_id, (time.monotonic() - start) * 1000)
        return True, None

    async def check_all(self, ids: list[str] | None = None) -> None:
        targets = ids if ids is not None else [c.id for c in self.registry.all()]
        await asyncio.gather(*(self.check(i) for i in targets))
        if ids is None:
            self.last_round = datetime.now(UTC)
            s = self.summary()
            log.info("stream check: %d up, %d down", s["ok"], s["down"])

    async def run(self, interval_seconds: float) -> None:
        while True:
            try:
                await self.check_all()
            except Exception:  # keep the loop alive whatever happens
                log.exception("stream check round failed")
            await asyncio.sleep(interval_seconds)
