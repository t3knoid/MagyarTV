"""MTVA channels (M1, M2, M4, M5, Duna, Duna World) via player.mediaklikk.hu.

The player page embeds a JW Player setup with the stream as ``"file": "...m3u8"``.
The URL is usually protocol-relative and JSON-escaped (``\\/``), and the page wants
a Referer from player.mediaklikk.hu. Older pages only had the URL on a line that
mentions ``index.m3u8``; that scan is kept as a fallback.

This is the part most likely to break when the site changes. When it does, save
the new page to ``tests/fixtures/`` and add a test before changing the patterns.
"""

from __future__ import annotations

import json
import re

from ..models import Channel, ResolvedStream
from .base import Source, SourceError

PLAYER_URL = "https://player.mediaklikk.hu/playernew/player.php?video={video}"
REFERER = "https://player.mediaklikk.hu/"

_FILE_RE = re.compile(r'["\']?file["\']?\s*:\s*["\']([^"\']+?\.m3u8[^"\']*)["\']')
_ANY_M3U8_RE = re.compile(r'["\']((?:https?:)?(?:\\?/){2}[^"\']+?\.m3u8[^"\']*)["\']')


def _normalise(raw: str) -> str:
    try:  # undo JSON escaping such as \/ and &
        url = json.loads(f'"{raw}"')
    except ValueError:
        url = raw.replace("\\/", "/")
    if url.startswith("//"):
        url = "https:" + url
    return url


def extract_stream_url(html: str) -> str:
    """Return the first HLS URL in a mediaklikk player page."""
    for pattern in (_FILE_RE, _ANY_M3U8_RE):
        for match in pattern.finditer(html):
            url = _normalise(match.group(1))
            if url.startswith("http"):
                return url
    raise SourceError("no .m3u8 URL found in mediaklikk player page")


class MediaklikkSource(Source):
    name = "mediaklikk"

    async def resolve(self, channel: Channel) -> ResolvedStream:
        video = self.require(channel, "video")
        html = await self.fetch_text(PLAYER_URL.format(video=video), headers={"Referer": REFERER})
        return ResolvedStream(url=extract_stream_url(html), headers={"Referer": REFERER})
