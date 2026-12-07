"""Source plug-in interface.

A source turns a :class:`Channel` into a :class:`ResolvedStream` (a playable HLS URL).
Each website gets its own module so a markup change breaks one channel, not all of them.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import ClassVar

import httpx

from ..models import Channel, ResolvedStream


class SourceError(RuntimeError):
    """Raised when a source cannot produce a stream URL."""


class Source(ABC):
    name: ClassVar[str]

    def __init__(self, client: httpx.AsyncClient):
        self.client = client

    @abstractmethod
    async def resolve(self, channel: Channel) -> ResolvedStream: ...

    def require(self, channel: Channel, key: str) -> str:
        value = channel.options.get(key)
        if not value:
            raise SourceError(f"channel '{channel.id}' ({self.name}) needs option '{key}'")
        return str(value)

    async def fetch_text(self, url: str, headers: dict[str, str] | None = None) -> str:
        try:
            r = await self.client.get(url, headers=headers, follow_redirects=True)
            r.raise_for_status()
        except httpx.HTTPError as e:
            raise SourceError(f"fetching {url} failed: {e}") from e
        return r.text
