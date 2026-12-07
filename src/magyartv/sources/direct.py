"""Channels with a fixed, public HLS URL (e.g. City TV)."""

from __future__ import annotations

from ..models import Channel, ResolvedStream
from .base import Source


class DirectSource(Source):
    name = "direct"

    async def resolve(self, channel: Channel) -> ResolvedStream:
        headers = dict(channel.options.get("headers") or {})
        return ResolvedStream(url=self.require(channel, "url"), headers=headers)
