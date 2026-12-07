"""Load the channel registry from ``channels.yaml``."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .models import Channel

_KNOWN_KEYS = {
    "id",
    "name",
    "number",
    "source",
    "logo",
    "epg_id",
    "guide",
    "enabled",
    "geo_note",
    "group",
    "hd",
}


class ChannelConfigError(ValueError):
    pass


def is_url(logo: str) -> bool:
    return logo.startswith(("http://", "https://"))


def _valid_logo(logo: object) -> bool:
    if not isinstance(logo, str) or not logo.strip():
        return False
    if "://" in logo:
        return is_url(logo)
    return "/" not in logo and "\\" not in logo and logo not in (".", "..")


def _groups(value: object) -> tuple[str, ...] | None:
    """``News``, ``Culture;Education`` (M3U style) or ``[Culture, Education]``; None if invalid."""
    if value is None:
        return ()
    items = value.split(";") if isinstance(value, str) else value
    if not isinstance(items, list) or not all(isinstance(g, str) for g in items):
        return None
    out = tuple(dict.fromkeys(g.strip() for g in items if g.strip()))
    return out or None


def load_channels(path: Path) -> list[Channel]:
    return parse_channels(path.read_text(encoding="utf-8"))


def parse_channels(text: str) -> list[Channel]:
    """Parse and validate the contents of a channels.yaml file."""
    try:
        data = yaml.safe_load(text) or {}
    except yaml.YAMLError as e:
        raise ChannelConfigError(f"invalid YAML: {e}") from e
    entries = data.get("channels", [])
    channels: list[Channel] = []
    seen: set[str] = set()
    for i, entry in enumerate(entries):
        for key in ("id", "name", "source"):
            if key not in entry:
                raise ChannelConfigError(f"channel #{i + 1} is missing '{key}'")
        if entry["id"] in seen:
            raise ChannelConfigError(f"duplicate channel id '{entry['id']}'")
        seen.add(entry["id"])
        logo = entry.get("logo")
        if logo is not None and not _valid_logo(logo):
            raise ChannelConfigError(
                f"channel '{entry['id']}': logo must be a file name in"
                " web/static/icons/channels/ or an http(s):// image URL"
            )
        groups = _groups(entry.get("group"))
        if groups is None:
            raise ChannelConfigError(
                f"channel '{entry['id']}': group must be a name or a list of names"
            )
        hd = entry.get("hd")
        if hd is not None and not isinstance(hd, bool):
            raise ChannelConfigError(f"channel '{entry['id']}': hd must be true or false")
        guide = entry.get("guide") or {}
        if guide and not (isinstance(guide, dict) and guide.get("source") and "id" in guide):
            raise ChannelConfigError(f"channel '{entry['id']}': guide needs 'source' and 'id'")
        channels.append(
            Channel(
                id=entry["id"],
                name=entry["name"],
                number=int(entry.get("number", i + 1)),
                source=entry["source"],
                options={k: v for k, v in entry.items() if k not in _KNOWN_KEYS},
                logo=logo,
                epg_id=entry.get("epg_id"),
                guide_source=guide.get("source"),
                guide_id=str(guide["id"]) if guide else None,
                enabled=bool(entry.get("enabled", True)),
                geo_note=entry.get("geo_note"),
                groups=groups,
                hd=hd,
            )
        )
    return channels


@dataclass
class ChannelDiff:
    """What changed between two versions of the registry, by channel id."""

    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)


class ChannelRegistry:
    """The channel list. Shared by reference (resolver, EPG, routes), so ``replace``
    updates it in place rather than building a new registry."""

    def __init__(self, channels: list[Channel]):
        self._set(channels)

    def _set(self, channels: list[Channel]) -> None:
        self._all = channels
        self._by_id = {c.id: c for c in channels}

    def replace(self, channels: list[Channel]) -> ChannelDiff:
        old = self._by_id
        new = {c.id: c for c in channels}
        diff = ChannelDiff(
            added=[i for i in new if i not in old],
            removed=[i for i in old if i not in new],
            changed=[i for i in new if i in old and new[i] != old[i]],
        )
        self._set(channels)
        return diff

    @classmethod
    def from_file(cls, path: Path) -> ChannelRegistry:
        return cls(load_channels(path))

    def all(self, include_disabled: bool = False) -> list[Channel]:
        return [c for c in self._all if include_disabled or c.enabled]

    def get(self, channel_id: str) -> Channel | None:
        c = self._by_id.get(channel_id)
        return c if c and c.enabled else None
