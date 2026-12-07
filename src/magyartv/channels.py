"""Load the channel registry from ``channels.yaml``."""

from __future__ import annotations

from pathlib import Path

import yaml

from .models import Channel

_KNOWN_KEYS = {"id", "name", "number", "source", "logo", "epg_id", "guide", "enabled", "geo_note"}


class ChannelConfigError(ValueError):
    pass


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
                logo=entry.get("logo"),
                epg_id=entry.get("epg_id"),
                guide_source=guide.get("source"),
                guide_id=str(guide["id"]) if guide else None,
                enabled=bool(entry.get("enabled", True)),
                geo_note=entry.get("geo_note"),
            )
        )
    return channels


class ChannelRegistry:
    def __init__(self, channels: list[Channel]):
        self._all = channels
        self._by_id = {c.id: c for c in channels}

    @classmethod
    def from_file(cls, path: Path) -> ChannelRegistry:
        return cls(load_channels(path))

    def all(self, include_disabled: bool = False) -> list[Channel]:
        return [c for c in self._all if include_disabled or c.enabled]

    def get(self, channel_id: str) -> Channel | None:
        c = self._by_id.get(channel_id)
        return c if c and c.enabled else None
