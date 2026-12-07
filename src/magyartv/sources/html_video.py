"""Pages with a plain HTML5 ``<video><source src=...>`` tag (e.g. Hatoscsatorna)."""

from __future__ import annotations

import re
from urllib.parse import urljoin

from ..models import Channel, ResolvedStream
from .base import Source, SourceError

_SOURCE_TAG_RE = re.compile(r"<(?:source|video)\b[^>]*\bsrc\s*=\s*[\"']([^\"']+)[\"']", re.I)


def extract_video_src(html: str, base_url: str) -> str:
    for match in _SOURCE_TAG_RE.finditer(html):
        src = match.group(1).strip()
        if ".m3u8" in src or src.endswith((".mp4", ".ts")):
            return urljoin(base_url, src)
    raise SourceError("no <video>/<source> stream found on page")


class HtmlVideoSource(Source):
    name = "html_video"

    async def resolve(self, channel: Channel) -> ResolvedStream:
        page = self.require(channel, "page")
        html = await self.fetch_text(page)
        return ResolvedStream(url=extract_video_src(html, page), headers={"Referer": page})
