"""Program guide from mediaklikk.hu (MTVA channels).

The guide widget on mediaklikk.hu loads one channel-day at a time by POSTing
``ChannelIds=<id>,`` and ``Date=YYYY-MM-DD`` (Budapest date) to
``programGuideInterface.php``. The reply is an HTML fragment with one
``<li class="program_body" data-from=... data-till=...>`` per program.

Guide channel ids: M1=1, M2=2, Duna=3, Duna World=4, M3=26, M4 Sport=30, M5=33,
M4 Sport+=34. Same endpoint and ids as iptv-org/epg's mediaklikk.hu config.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from html.parser import HTMLParser

import httpx

from ..models import Program

log = logging.getLogger(__name__)

GUIDE_URL = (
    "https://mediaklikk.hu/wp-content/plugins/hms-global-widgets/widgets/"
    "programGuide/programGuideInterface.php"
)
DEFAULT_LENGTH = timedelta(minutes=30)
_WS = re.compile(r"\s+")


@dataclass
class _Item:
    start: datetime
    stop: datetime | None
    title: str = ""
    episode: str = ""
    description: str = ""
    image: str | None = None


def _parse_time(value: str | None) -> datetime | None:
    """Parse '2022-10-28 00:00:46+0200'. The site sends just '+0200' when unknown."""
    if not value or value.startswith("+"):
        return None
    try:
        return datetime.strptime(value.strip(), "%Y-%m-%d %H:%M:%S%z").astimezone(UTC)
    except ValueError:
        return None


def _clean(text: str) -> str:
    return _WS.sub(" ", text).strip()


class _GuideParser(HTMLParser):
    """Collects program_body items. Tracks which block we're in by class name."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.items: list[_Item] = []
        self._cur: _Item | None = None
        self._stack: list[tuple[str, str]] = []  # (tag, class) of open elements in the item
        self._field: str | None = None
        self._buf: list[str] = []

    def _in(self, cls: str) -> bool:
        return any(cls in c.split() for _, c in self._stack)

    def _finish(self) -> None:
        if self._cur is not None:
            self.items.append(self._cur)
        self._cur, self._stack, self._field = None, [], None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = dict(attrs)
        cls = a.get("class") or ""
        if tag == "li" and "program_body" in cls.split():
            self._finish()  # tolerate a missing </li>
            start = _parse_time(a.get("data-from"))
            if start is not None:
                self._cur = _Item(start=start, stop=_parse_time(a.get("data-till")))
            return
        if self._cur is None:
            return
        if tag in ("br", "img", "input", "meta", "link", "hr"):
            if tag == "br" and self._field:
                self._buf.append("\n")
            return
        self._stack.append((tag, cls))
        if "program_photo" in cls.split():
            m = re.search(r"url\(['\"]?([^'\")]+)", a.get("style") or "")
            if m:
                url = m.group(1)
                self._cur.image = "https:" + url if url.startswith("//") else url
        if tag == "h1" and self._in("program_info"):
            self._start_field("title")
        elif tag == "p" and self._in("program_description"):
            self._start_field("description")
        elif tag == "p" and self._in("program_info"):
            self._start_field("episode")

    def _start_field(self, name: str) -> None:
        self._field = name
        self._buf = []

    def handle_endtag(self, tag: str) -> None:
        if self._cur is None:
            return
        if tag == "li" and not any(t == "li" for t, _ in self._stack):
            self._finish()
            return
        if self._field and tag in ("h1", "p"):
            text = "\n".join(_clean(line) for line in "".join(self._buf).split("\n"))
            text = text.strip()
            if not getattr(self._cur, self._field):
                setattr(self._cur, self._field, text)
            self._field = None
        # Pop back to the matching open tag; ignore stray end tags.
        if any(t == tag for t, _ in self._stack):
            while self._stack and self._stack.pop()[0] != tag:
                pass

    def close(self) -> None:
        super().close()
        self._finish()

    def handle_data(self, data: str) -> None:
        if self._field:
            self._buf.append(data)


def parse_items(html: str) -> list[_Item]:
    p = _GuideParser()
    p.feed(html)
    p.close()
    return p.items


def to_programs(items: list[_Item], channel_id: str) -> list[Program]:
    """Sort, de-duplicate and fill unknown end times from the next start."""
    by_start = {it.start: it for it in items}
    ordered = [by_start[k] for k in sorted(by_start)]
    out: list[Program] = []
    for i, it in enumerate(ordered):
        if not it.title:
            continue
        nxt = ordered[i + 1].start if i + 1 < len(ordered) else None
        stop = it.stop
        if stop is None or stop <= it.start:
            stop = nxt or it.start + DEFAULT_LENGTH
        desc = "\n".join(x for x in (it.episode, it.description) if x) or None
        out.append(Program(channel_id, it.start, stop, it.title, desc))
    return out


def parse_guide(html: str, channel_id: str) -> list[Program]:
    return to_programs(parse_items(html), channel_id)


async def fetch_day(client: httpx.AsyncClient, guide_id: str | int, day: date) -> str:
    r = await client.post(
        GUIDE_URL,
        data={"ChannelIds": f"{guide_id},", "Date": day.isoformat()},
        headers={"Referer": "https://mediaklikk.hu/", "X-Requested-With": "XMLHttpRequest"},
    )
    r.raise_for_status()
    return r.text


async def fetch_channel(
    client: httpx.AsyncClient, channel_id: str, guide_id: str | int, days: list[date]
) -> list[Program]:
    """Fetch several days and merge them, so each day's last item gets a real end time."""
    items: list[_Item] = []
    for day in days:
        items += parse_items(await fetch_day(client, guide_id, day))
    return to_programs(items, channel_id)
