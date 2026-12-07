"""Resolve channels to stream URLs, with a TTL cache and one in-flight lookup per channel."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass

import httpx

from .channels import ChannelRegistry
from .models import Channel, ResolvedStream
from .sources import SOURCES, SourceError

log = logging.getLogger(__name__)


class UnknownChannel(KeyError):
    pass


@dataclass
class _Entry:
    stream: ResolvedStream
    expires: float


class Resolver:
    def __init__(self, registry: ChannelRegistry, client: httpx.AsyncClient, ttl: int):
        self.registry = registry
        self.client = client
        self.ttl = ttl
        self._cache: dict[str, _Entry] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self.last_error: dict[str, str] = {}

    def channel(self, channel_id: str) -> Channel:
        ch = self.registry.get(channel_id)
        if ch is None:
            raise UnknownChannel(channel_id)
        return ch

    async def resolve(self, channel_id: str, *, force: bool = False) -> ResolvedStream:
        ch = self.channel(channel_id)
        lock = self._locks.setdefault(ch.id, asyncio.Lock())
        async with lock:
            entry = self._cache.get(ch.id)
            if entry and not force and entry.expires > time.monotonic():
                return entry.stream
            source_cls = SOURCES.get(ch.source)
            if source_cls is None:
                raise SourceError(f"channel '{ch.id}' uses unknown source '{ch.source}'")
            try:
                stream = await source_cls(self.client).resolve(ch)
            except SourceError as e:
                self.last_error[ch.id] = str(e)
                log.warning("resolve %s failed: %s", ch.id, e)
                raise
            self.last_error.pop(ch.id, None)
            self._cache[ch.id] = _Entry(stream, time.monotonic() + self.ttl)
            log.info("resolved %s -> %s", ch.id, stream.url)
            return stream

    def invalidate(self, channel_id: str) -> None:
        self._cache.pop(channel_id, None)

    def forget(self, channel_id: str) -> None:
        """Drop everything known about a channel, after channels.yaml changed or removed it."""
        self._cache.pop(channel_id, None)
        self.last_error.pop(channel_id, None)
