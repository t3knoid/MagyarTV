"""Electronic program guide.

Two kinds of input fill the ``programs`` table:

- native scrapers, chosen per channel with ``guide: {source, id}`` in channels.yaml
  (currently ``mediaklikk``), and
- external XMLTV feeds from ``MAGYARTV_EPG_URLS``, matched on ``epg_id``.

Native data for a channel replaces what was stored for it from that day on.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx

from ..channels import ChannelRegistry
from ..db import Database
from ..models import Program
from . import mediaklikk, xmltv

log = logging.getLogger(__name__)

GuideFetcher = Callable[[httpx.AsyncClient, str, str, list[date]], Awaitable[list[Program]]]
GUIDE_SOURCES: dict[str, GuideFetcher] = {"mediaklikk": mediaklikk.fetch_channel}
GUIDE_TZ = ZoneInfo("Europe/Budapest")  # the guide sites' day boundaries


def _row(r) -> Program:
    return Program(
        channel_id=r["channel_id"],
        start=datetime.fromisoformat(r["start"]),
        stop=datetime.fromisoformat(r["stop"]),
        title=r["title"],
        description=r["description"],
        category=r["category"],
    )


class EPG:
    def __init__(self, db: Database, registry: ChannelRegistry, client: httpx.AsyncClient):
        self.db = db
        self.registry = registry
        self.client = client
        self.last_refresh: datetime | None = None
        self.last_error: str | None = None
        self.channel_status: dict[str, dict] = {}

    def store(self, programs: list[Program], keep_days: int) -> int:
        cutoff = (datetime.now(UTC) - timedelta(hours=12)).isoformat()
        horizon = (datetime.now(UTC) + timedelta(days=keep_days)).isoformat()
        rows = [
            (
                p.channel_id,
                p.start.isoformat(),
                p.stop.isoformat(),
                p.title,
                p.description,
                p.category,
            )
            for p in programs
            if p.stop.isoformat() > cutoff and p.start.isoformat() < horizon
        ]
        with self.db.transaction() as c:
            c.execute("DELETE FROM programs WHERE stop < ?", (cutoff,))
            c.executemany("INSERT OR REPLACE INTO programs VALUES (?, ?, ?, ?, ?, ?)", rows)
        return len(rows)

    def replace_channel(self, channel_id: str, programs: list[Program]) -> int:
        """Store a native scrape. It replaces every stored row for the channel that is still
        running when the new data begins, so a shifted schedule never leaves overlaps."""
        if not programs:
            return 0
        first = min(p.start for p in programs).isoformat()
        rows = [
            (
                p.channel_id,
                p.start.isoformat(),
                p.stop.isoformat(),
                p.title,
                p.description,
                p.category,
            )
            for p in programs
        ]
        with self.db.transaction() as c:
            c.execute(
                "DELETE FROM programs WHERE channel_id = ? AND stop > ?", (channel_id, first)
            )
            c.executemany("INSERT OR REPLACE INTO programs VALUES (?, ?, ?, ?, ?, ?)", rows)
        return len(rows)

    async def refresh_native(self, keep_days: int, errors: list[str]) -> int:
        today = datetime.now(GUIDE_TZ).date()
        # Start from yesterday so whatever is airing just after midnight is covered.
        days = [today + timedelta(days=i) for i in range(-1, max(1, keep_days))]
        total = 0
        for ch in self.registry.all():
            if not ch.guide_source:
                continue
            fetch = GUIDE_SOURCES.get(ch.guide_source)
            if fetch is None:
                errors.append(f"{ch.id}: unknown guide source '{ch.guide_source}'")
                continue
            try:
                progs = await fetch(self.client, ch.id, ch.guide_id or "", days)
                n = await asyncio.to_thread(self.replace_channel, ch.id, progs)
                self.channel_status[ch.id] = {
                    "source": ch.guide_source,
                    "programs": n,
                    "error": None,
                }
                total += n
                if not n:
                    errors.append(f"{ch.id}: {ch.guide_source} returned no programs")
            except (httpx.HTTPError, ValueError) as e:
                self.channel_status[ch.id] = {
                    "source": ch.guide_source,
                    "programs": 0,
                    "error": str(e),
                }
                errors.append(f"{ch.id}: {e}")
                log.warning("guide %s for %s failed: %s", ch.guide_source, ch.id, e)
        return total

    async def refresh(self, urls: list[str], keep_days: int) -> int:
        errors: list[str] = []
        total = await self.refresh_native(keep_days, errors)
        wanted = {c.epg_id: c.id for c in self.registry.all() if c.epg_id}
        for url in urls if wanted else []:
            try:
                r = await self.client.get(url, follow_redirects=True, timeout=120)
                r.raise_for_status()
                progs = await asyncio.to_thread(lambda d=r.content: list(xmltv.parse(d, wanted)))
                total += await asyncio.to_thread(self.store, progs, keep_days)
            except (httpx.HTTPError, ValueError, SyntaxError) as e:
                errors.append(f"{url}: {e}")
                log.warning("EPG refresh from %s failed: %s", url, e)
        await asyncio.to_thread(self.prune)
        self.last_refresh = datetime.now(UTC)
        self.last_error = "; ".join(errors) or None
        log.info("EPG refresh stored %d programs", total)
        return total

    def prune(self) -> None:
        cutoff = (datetime.now(UTC) - timedelta(hours=12)).isoformat()
        self.db.execute("DELETE FROM programs WHERE stop < ?", (cutoff,))

    def now_next(self, at: datetime | None = None) -> dict[str, list[Program]]:
        at_s = (at or datetime.now(UTC)).isoformat()
        rows = self.db.query(
            "SELECT * FROM programs WHERE stop > ? ORDER BY channel_id, start", (at_s,)
        )
        out: dict[str, list[Program]] = {}
        for r in rows:
            lst = out.setdefault(r["channel_id"], [])
            if len(lst) < 2:
                lst.append(_row(r))
        return out

    def programs(self, channel_id: str | None = None, hours: int = 72) -> list[Program]:
        now = datetime.now(UTC)
        sql = "SELECT * FROM programs WHERE stop > ? AND start < ?"
        params: list = [now.isoformat(), (now + timedelta(hours=hours)).isoformat()]
        if channel_id:
            sql += " AND channel_id = ?"
            params.append(channel_id)
        return [_row(r) for r in self.db.query(sql + " ORDER BY channel_id, start", tuple(params))]
