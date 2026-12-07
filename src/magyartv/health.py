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
        if "#EXTM3U" not in r.text[:1024]:
            return False, "not an HLS playlist"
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
