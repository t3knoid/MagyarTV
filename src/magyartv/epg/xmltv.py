"""Parse and write XMLTV (https://wiki.xmltv.org/index.php/XMLTVFormat)."""

from __future__ import annotations

import gzip
import io
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime

from ..models import Channel, Program

_FMT = "%Y%m%d%H%M%S %z"


def parse_time(value: str) -> datetime:
    value = value.strip()
    if " " not in value:  # no offset given; XMLTV says assume UTC
        value += " +0000"
    stamp, offset = value.split(" ", 1)
    stamp = stamp[:14].ljust(14, "0")
    return datetime.strptime(f"{stamp} {offset}", _FMT).astimezone(UTC)


def format_time(value: datetime) -> str:
    return value.astimezone(UTC).strftime(_FMT)


def _text(elem: ET.Element, tag: str, lang: str = "hu") -> str | None:
    found = elem.findall(tag)
    if not found:
        return None
    for f in found:
        if f.get("lang") == lang and f.text:
            return f.text.strip()
    return (found[0].text or "").strip() or None


def parse(data: bytes, wanted: dict[str, str]) -> Iterator[Program]:
    """Yield programs for upstream channel ids in ``wanted`` (upstream id -> our id)."""
    if data[:2] == b"\x1f\x8b":
        data = gzip.decompress(data)
    for _, elem in ET.iterparse(io.BytesIO(data), events=("end",)):
        if elem.tag not in ("programme", "program"):  # "program": lenient, non-standard
            continue
        ours = wanted.get(elem.get("channel", ""))
        if ours and elem.get("start") and elem.get("stop"):
            try:
                prog = Program(
                    channel_id=ours,
                    start=parse_time(elem.get("start", "")),
                    stop=parse_time(elem.get("stop", "")),
                    title=_text(elem, "title") or "",
                    description=_text(elem, "desc"),
                    category=_text(elem, "category"),
                )
            except ValueError:
                prog = None
            if prog:
                yield prog
        elem.clear()


def render(
    channels: Iterable[Channel], programs: Iterable[Program], logo_url=lambda c: None
) -> bytes:
    root = ET.Element("tv", {"generator-info-name": "magyartv"})
    for ch in channels:
        c = ET.SubElement(root, "channel", {"id": ch.id})
        ET.SubElement(c, "display-name", {"lang": "hu"}).text = ch.name
        # The channel number too: Plex matches guide channels to a tuner lineup by it.
        ET.SubElement(c, "display-name").text = str(ch.number)
        if logo := logo_url(ch):
            ET.SubElement(c, "icon", {"src": logo})
    for p in programs:
        e = ET.SubElement(
            root,
            "programme",
            {"channel": p.channel_id, "start": format_time(p.start), "stop": format_time(p.stop)},
        )
        ET.SubElement(e, "title", {"lang": "hu"}).text = p.title
        if p.description:
            ET.SubElement(e, "desc", {"lang": "hu"}).text = p.description
        if p.category:
            ET.SubElement(e, "category", {"lang": "hu"}).text = p.category
    ET.indent(root)
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="utf-8")
