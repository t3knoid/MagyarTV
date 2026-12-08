"""HLS proxy.

``/stream/{id}/index.m3u8`` resolves the channel, fetches the upstream playlist with
the headers it needs, and rewrites every URI to point back here with a signed
``u``/``s`` pair. Browsers then play it same-origin (no CORS, no Referer problems).
"""

from __future__ import annotations

import logging

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse, StreamingResponse
from starlette.background import BackgroundTask

from ..health import playlist_problem
from ..hls import decode_url, rewrite_playlist, single_variant
from ..resolver import UnknownChannel
from ..segcache import TooLarge, UpstreamError
from ..sources import SourceError
from .deps import link_params, require_auth, state

log = logging.getLogger(__name__)
router = APIRouter(prefix="/stream/{channel_id}", dependencies=[Depends(require_auth)])

M3U8 = "application/vnd.apple.mpegurl"
_PASS_HEADERS = ("content-type", "content-length", "cache-control")


async def _upstream(request: Request, channel_id: str):
    st = state(request)
    try:
        return st, await st.resolver.resolve(channel_id)
    except UnknownChannel as e:
        raise HTTPException(404, "unknown channel") from e
    except SourceError as e:
        st.health.record(channel_id, False, f"could not resolve: {e}")
        raise HTTPException(502, f"could not resolve stream: {e}") from e


def _verified(request: Request, channel_id: str, u: str, s: str) -> str:
    url = decode_url(state(request).settings.signing_key, channel_id, u, s)
    if url is None:
        raise HTTPException(403, "bad signature")
    return url


def parse_quality(value: str | None) -> tuple[bool, int | None]:
    """``?quality=``: absent = every variant; ``best`` = the top one; ``720`` = the best up
    to 720 lines. Returns (one variant only?, height cap)."""
    if not value:
        return False, None
    if value == "best":
        return True, None
    if value.isdigit() and int(value) > 0:
        return True, int(value)
    raise HTTPException(400, "quality must be 'best' or a picture height such as 720")


async def _proxy_playlist(
    request: Request,
    channel_id: str,
    url: str,
    headers: dict,
    quality: tuple[bool, int | None] = (False, None),
) -> Response:
    st = state(request)
    try:
        r = await st.client.get(url, headers=headers, follow_redirects=True)
    except httpx.HTTPError as e:
        st.health.record(channel_id, False, str(e) or type(e).__name__)
        raise HTTPException(502, f"upstream error: {e}") from e
    if r.status_code in (401, 403, 404, 410):
        # Signed upstream URLs expire; drop the cache so the next request re-resolves.
        st.resolver.invalidate(channel_id)
    problem = playlist_problem(r.text) if r.is_success else f"upstream returned {r.status_code}"
    st.health.record(channel_id, problem is None, problem)
    if not r.is_success:
        raise HTTPException(502, f"upstream returned {r.status_code}")
    st.health.note_playlist(channel_id, r.text)
    if "#EXTINF" in r.text:  # a media playlist: read its new segments ahead of the player
        st.segments.watch(channel_id, url, headers, r.text, str(r.url))
    text = r.text
    if quality[0]:  # ffmpeg-based clients open every variant they're given
        text = single_variant(text, str(r.url), quality[1]) or text
    body = rewrite_playlist(
        text,
        str(r.url),
        key=st.settings.signing_key,
        channel_id=channel_id,
        proxy_base=f"/stream/{channel_id}",
        extra=link_params(request),
    )
    return Response(body, media_type=M3U8, headers={"Cache-Control": "no-cache"})


@router.get("/index.m3u8")
async def index(channel_id: str, request: Request, quality: str | None = None) -> Response:
    picked = parse_quality(quality)
    st, stream = await _upstream(request, channel_id)
    if st.settings.proxy_mode == "never":
        return RedirectResponse(stream.url, status_code=302)
    return await _proxy_playlist(request, channel_id, stream.url, stream.headers, picked)


@router.get("/playlist")
async def sub_playlist(channel_id: str, u: str, s: str, request: Request) -> Response:
    url = _verified(request, channel_id, u, s)  # check before touching upstream
    _, stream = await _upstream(request, channel_id)
    return await _proxy_playlist(request, channel_id, url, stream.headers)


@router.get("/segment")
@router.get("/segment.{ext}")  # the extension is only there for ffmpeg; the signed URL decides
async def segment(channel_id: str, u: str, s: str, request: Request) -> Response:
    url = _verified(request, channel_id, u, s)  # check before touching upstream
    st, stream = await _upstream(request, channel_id)
    headers = dict(stream.headers)
    rng = request.headers.get("range")
    if st.segments.enabled and not rng:
        try:
            hit = await st.segments.fetch(url, headers)
        except UpstreamError as e:
            raise HTTPException(502, f"upstream returned {e.status}") from e
        except httpx.HTTPError as e:
            raise HTTPException(502, f"upstream error: {e}") from e
        except TooLarge:
            pass  # not a normal segment; stream it through below
        else:
            return Response(hit.data, media_type=hit.content_type or "video/mp2t")
    if rng:
        headers["Range"] = rng
    req = st.client.build_request("GET", url, headers=headers)
    try:
        r = await st.client.send(req, stream=True, follow_redirects=True)
    except httpx.HTTPError as e:
        raise HTTPException(502, f"upstream error: {e}") from e
    if r.status_code >= 400:
        await r.aclose()
        raise HTTPException(502, f"upstream returned {r.status_code}")
    passed = {k: v for k, v in r.headers.items() if k.lower() in _PASS_HEADERS}
    return StreamingResponse(
        r.aiter_raw(),
        status_code=r.status_code,
        headers=passed,
        background=BackgroundTask(r.aclose),
    )
