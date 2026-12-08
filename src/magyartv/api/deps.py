"""Shared app state, auth, and URL helpers for route modules."""

from __future__ import annotations

import asyncio
import hmac
import logging
from dataclasses import dataclass, field
from urllib.parse import urlencode

import httpx
from fastapi import HTTPException, Request

from ..channels import ChannelDiff, ChannelRegistry, is_url, load_channels
from ..config import Settings
from ..db import Database
from ..epg import EPG
from ..health import HealthChecker
from ..models import Channel
from ..recordings import Recorder
from ..resolver import Resolver
from ..segcache import SegmentCache
from ..tuner import Tuner

COOKIE = "magyartv_token"
log = logging.getLogger("magyartv")


@dataclass
class AppState:
    settings: Settings
    registry: ChannelRegistry
    client: httpx.AsyncClient
    resolver: Resolver
    db: Database
    epg: EPG
    recorder: Recorder
    segments: SegmentCache
    health: HealthChecker
    tuner: Tuner
    background: bool = False  # run follow-up work (guide refresh) in the background
    _guide_task: asyncio.Task | None = field(default=None, repr=False)
    _tasks: set[asyncio.Task] = field(default_factory=set, repr=False)

    def reload_channels(self) -> ChannelDiff:
        """Re-read channels.yaml into the live registry.

        Raises ``ChannelConfigError`` or ``OSError`` and keeps the old channels if the
        file can't be read or doesn't validate. Cached stream URLs of changed and removed
        channels are dropped, and a guide refresh starts if channels were added or changed.
        Streams already playing and recordings already running carry on.
        """
        diff = self.registry.replace(load_channels(self.settings.channels_file))
        for cid in diff.removed + diff.changed:
            self.resolver.forget(cid)
        for cid in diff.removed:
            self.epg.channel_status.pop(cid, None)
        for cid in diff.removed + diff.changed:
            self.health.forget(cid)
        log.info(
            "channels reloaded: %d enabled; added %s, removed %s, changed %s",
            len(self.registry.all()),
            diff.added or "-",
            diff.removed or "-",
            diff.changed or "-",
        )
        if self.background and (diff.added or diff.changed):
            self._refresh_guide()
            self.spawn(self.health.check_all(diff.added + diff.changed), "health-reload")
        return diff

    def spawn(self, coro, name: str) -> None:
        """Run a one-off background task, keeping a reference until it finishes."""
        task = asyncio.get_running_loop().create_task(coro, name=name)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _refresh_guide(self) -> None:
        if self._guide_task and not self._guide_task.done():
            return
        self._guide_task = asyncio.get_running_loop().create_task(
            self.epg.refresh(self.settings.epg_urls, self.settings.epg_days),
            name="epg-reload",
        )


def state(request: Request) -> AppState:
    return request.app.state.mtv


def presented_token(request: Request) -> str | None:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return request.query_params.get("token") or request.cookies.get(COOKIE)


def token_ok(settings: Settings, token: str | None) -> bool:
    if not settings.access_token:
        return True
    return bool(token) and hmac.compare_digest(token, settings.access_token)


def require_auth(request: Request) -> None:
    if not token_ok(state(request).settings, presented_token(request)):
        raise HTTPException(401, "missing or invalid token")


def link_params(request: Request) -> dict[str, str]:
    """Query params to carry on generated links.

    External IPTV players can't hold cookies, so when the caller authenticated with
    ?token= we repeat it on every URL we hand out.
    """
    tok = request.query_params.get("token")
    return {"token": tok} if tok else {}


def absolute(request: Request, path: str, params: dict[str, str] | None = None) -> str:
    base = str(request.base_url).rstrip("/")
    q = {**link_params(request), **(params or {})}
    return f"{base}{path}" + (f"?{urlencode(q)}" if q else "")


def logo_url(request: Request, ch: Channel) -> str | None:
    """A bundled logo file as an absolute URL on this server, or a remote logo URL as is."""
    if not ch.logo:
        return None
    if is_url(ch.logo):
        return ch.logo
    return absolute(request, f"/static/icons/channels/{ch.logo}", {})
