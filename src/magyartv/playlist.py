"""Render the M3U playlist consumed by IPTV players (TiviMate, Kodi, VLC, Jellyfin)."""

from __future__ import annotations

from collections.abc import Callable, Iterable

from .models import Channel


def _attr(value: str) -> str:
    return value.replace('"', "'")


def render_m3u(
    channels: Iterable[Channel],
    *,
    stream_url: Callable[[Channel], str],
    logo_url: Callable[[Channel], str | None],
    epg_url: str | None = None,
    group: str = "Magyar",
) -> str:
    header = "#EXTM3U"
    if epg_url:
        header += f' url-tvg="{_attr(epg_url)}" x-tvg-url="{_attr(epg_url)}"'
    lines = [header]
    for ch in channels:
        attrs = {
            "tvg-id": ch.id,
            "tvg-name": ch.name,
            "tvg-chno": str(ch.number),
            "group-title": ";".join(ch.groups) or group,
        }
        if logo := logo_url(ch):
            attrs["tvg-logo"] = logo
        rendered = " ".join(f'{k}="{_attr(v)}"' for k, v in attrs.items())
        lines.append(f"#EXTINF:-1 {rendered},{ch.name}")
        lines.append(stream_url(ch))
    return "\n".join(lines) + "\n"
