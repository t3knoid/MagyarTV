"""Plain data types shared across modules."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class Channel:
    id: str
    name: str
    number: int
    source: str
    options: dict[str, Any] = field(default_factory=dict)
    logo: str | None = None
    epg_id: str | None = None
    guide_source: str | None = None  # native guide scraper, e.g. "mediaklikk"
    guide_id: str | None = None  # that scraper's id for the channel
    enabled: bool = True
    geo_note: str | None = None
    hd: bool | None = None  # override HD detection; None = detect from the stream
    groups: tuple[str, ...] = ()  # categories, e.g. ("News",); M3U group-title and UI filters


@dataclass(frozen=True)
class ResolvedStream:
    """A playable HLS URL plus the headers upstream expects when fetching it."""

    url: str
    headers: dict[str, str] = field(default_factory=dict)
    resolved_at: datetime = field(default_factory=datetime.now)


@dataclass(frozen=True)
class Program:
    channel_id: str
    start: datetime
    stop: datetime
    title: str
    description: str | None = None
    category: str | None = None
