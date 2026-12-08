"""FastAPI application factory."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import signal
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import Depends, FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from . import __version__
from .api import channels as channels_api
from .api import hdhr as hdhr_api
from .api import recordings as recordings_api
from .api import stream as stream_api
from .api.deps import COOKIE, AppState, require_auth, state, token_ok
from .channels import ChannelConfigError, ChannelRegistry
from .config import Settings, get_settings
from .db import Database
from .epg import EPG
from .health import HealthChecker
from .recordings import Recorder
from .resolver import Resolver
from .segcache import SegmentCache
from .tuner import Tuner

log = logging.getLogger("magyartv")
STATIC = Path(__file__).parent / "web" / "static"


async def _epg_loop(st: AppState) -> None:
    while True:
        await st.epg.refresh(st.settings.epg_urls, st.settings.epg_days)
        await asyncio.sleep(st.settings.epg_refresh_hours * 3600)


def _reload_on_signal(st: AppState) -> None:
    try:
        st.reload_channels()
    except (ChannelConfigError, OSError) as e:
        log.error("channels reload failed, keeping the old list: %s", e)


def create_app(settings: Settings | None = None, *, background: bool = True) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        client = httpx.AsyncClient(
            timeout=settings.http_timeout,
            headers={"User-Agent": settings.user_agent},
            limits=httpx.Limits(max_connections=50),
        )
        registry = ChannelRegistry.from_file(settings.channels_file)
        db = Database(settings.db_path)
        resolver = Resolver(registry, client, settings.resolve_ttl_seconds)
        st = AppState(
            settings=settings,
            registry=registry,
            client=client,
            resolver=resolver,
            db=db,
            epg=EPG(db, registry, client),
            recorder=Recorder(db, resolver, settings),
            segments=SegmentCache(client, settings.segment_cache_mb * 1024 * 1024),
            health=HealthChecker(registry, resolver, client, timeout=settings.health_check_timeout),
            tuner=Tuner(resolver, settings),
            background=background,
        )
        app.state.mtv = st
        tasks = []
        hup = False
        if background:
            tasks = [
                asyncio.create_task(st.recorder.run_scheduler(), name="scheduler"),
                asyncio.create_task(_epg_loop(st), name="epg"),
            ]
            if settings.health_check_minutes > 0:
                tasks.append(
                    asyncio.create_task(
                        st.health.run(settings.health_check_minutes * 60), name="health"
                    )
                )
            # `kill -HUP` / `docker compose kill -s HUP` reloads channels.yaml (not on Windows).
            if hasattr(signal, "SIGHUP"):
                with contextlib.suppress(NotImplementedError, RuntimeError):
                    asyncio.get_running_loop().add_signal_handler(
                        signal.SIGHUP, _reload_on_signal, st
                    )
                    hup = True
        try:
            yield
        finally:
            if hup:
                asyncio.get_running_loop().remove_signal_handler(signal.SIGHUP)
            await st.recorder.shutdown()
            await st.tuner.shutdown()
            await st.segments.close()
            if st._guide_task:
                tasks.append(st._guide_task)
            tasks.extend(st._tasks)
            for t in tasks:
                t.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await t
            await client.aclose()
            db.close()

    app = FastAPI(title="MagyarTV", version=__version__, lifespan=lifespan)

    @app.get("/healthz", include_in_schema=False)
    async def healthz(request: Request) -> dict:
        st = state(request)
        return {
            "status": "ok",
            "version": __version__,
            "channels": len(st.registry.all()),
            "epg_last_refresh": st.epg.last_refresh.isoformat() if st.epg.last_refresh else None,
            "epg_error": st.epg.last_error,
            "guide": st.epg.channel_status,
            "resolve_errors": st.resolver.last_error,
            "ffmpeg": st.recorder.ffmpeg_available(),
            "segment_cache": st.segments.stats(),
            "streams": st.health.summary(),
            "tuners_in_use": len(st.tuner.active),
        }

    @app.get("/login", include_in_schema=False)
    async def login(token: str, request: Request, next: str = "/"):
        if not token_ok(state(request).settings, token):
            return JSONResponse({"detail": "invalid token"}, status_code=401)
        target = next if next.startswith("/") and not next.startswith("//") else "/"
        resp = RedirectResponse(target, status_code=303)
        resp.set_cookie(COOKIE, token, httponly=True, samesite="lax", max_age=60 * 60 * 24 * 365)
        return resp

    @app.middleware("http")
    async def revalidate_app_files(request: Request, call_next):
        """Make browsers check the web app's files with the server on every load.

        Without Cache-Control they guess a freshness time from Last-Modified and keep
        serving an old app.js after an update (the service worker's network-first fetch
        goes through that cache too). With no-cache an unchanged file costs a 304.
        """
        resp = await call_next(request)
        path = request.url.path
        if path in ("/", "/sw.js") or path.startswith("/static/"):
            resp.headers.setdefault("Cache-Control", "no-cache")
        return resp

    @app.middleware("http")
    async def stream_cors(request: Request, call_next):
        """Let a Chromecast (or any web player on another origin) read /stream/.

        Cast receivers are web pages on Google's origin that fetch playlists and segments
        themselves. No cookies are involved ("*" can't carry them), so this exposes nothing
        a request with the token in its URL couldn't already get.
        """
        if not request.url.path.startswith("/stream/"):
            return await call_next(request)
        if request.method == "OPTIONS":  # preflight, e.g. for a Range header
            resp = Response(status_code=204)
        else:
            resp = await call_next(request)
        resp.headers["Access-Control-Allow-Origin"] = "*"
        resp.headers["Access-Control-Allow-Methods"] = "GET, HEAD, OPTIONS"
        resp.headers["Access-Control-Allow-Headers"] = "Range"
        resp.headers["Access-Control-Expose-Headers"] = "Content-Length, Content-Range"
        return resp

    app.include_router(channels_api.router)
    app.include_router(stream_api.router)
    app.include_router(recordings_api.router)
    if settings.hdhr_enabled:
        # Root for open servers; /hdhr/{token} for tuner clients that can't send a token.
        app.include_router(hdhr_api.router, dependencies=[Depends(require_auth)])
        app.include_router(
            hdhr_api.router,
            prefix="/hdhr/{token}",
            dependencies=[Depends(hdhr_api.require_path_token)],
            include_in_schema=False,
        )

    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    @app.get("/sw.js", include_in_schema=False)
    async def service_worker() -> FileResponse:
        # Served from the root so its scope covers the whole app.
        return FileResponse(STATIC / "sw.js", media_type="text/javascript")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app
