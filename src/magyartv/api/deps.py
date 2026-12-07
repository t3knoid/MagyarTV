"""Shared app state, auth, and URL helpers for route modules."""

from __future__ import annotations

import hmac
from dataclasses import dataclass
from urllib.parse import urlencode

import httpx
from fastapi import HTTPException, Request

from ..channels import ChannelRegistry
from ..config import Settings
from ..db import Database
from ..epg import EPG
from ..models import Channel
from ..recordings import Recorder
from ..resolver import Resolver

COOKIE = "magyartv_token"


@dataclass
class AppState:
    settings: Settings
    registry: ChannelRegistry
    client: httpx.AsyncClient
    resolver: Resolver
    db: Database
    epg: EPG
    recorder: Recorder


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
    return absolute(request, f"/static/icons/channels/{ch.logo}", {}) if ch.logo else None
