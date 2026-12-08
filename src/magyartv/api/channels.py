"""Channel list, M3U playlist, and XMLTV guide."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from ..channels import ChannelConfigError
from ..epg import xmltv
from ..hls import HD_HEIGHT
from ..playlist import render_m3u
from ..sources import SourceError
from .deps import absolute, logo_url, require_auth, state
from .stream import parse_quality

router = APIRouter(dependencies=[Depends(require_auth)])


def _prog(p) -> dict | None:
    if p is None:
        return None
    return {
        "title": p.title,
        "start": p.start.isoformat(),
        "stop": p.stop.isoformat(),
        "description": p.description,
        "category": p.category,
    }


@router.get("/api/channels")
async def list_channels(request: Request) -> list[dict]:
    st = state(request)
    guide = st.epg.now_next()
    out = []
    for ch in st.registry.all():
        progs = guide.get(ch.id, [])
        height = st.health.height(ch.id)
        hd = ch.hd if ch.hd is not None else (height >= HD_HEIGHT if height else None)
        out.append(
            {
                "id": ch.id,
                "name": ch.name,
                "number": ch.number,
                "groups": list(ch.groups),
                "hd": hd,
                "height": height,
                "logo": logo_url(request, ch),
                "stream": absolute(request, f"/stream/{ch.id}/index.m3u8"),
                "now": _prog(progs[0] if progs else None),
                "next": _prog(progs[1] if len(progs) > 1 else None),
                "error": st.resolver.last_error.get(ch.id),
                "health": st.health.get(ch.id),
                "geo_note": ch.geo_note,
            }
        )
    return out


@router.post("/api/channels/reload")
async def reload_channels(request: Request) -> dict:
    """Re-read channels.yaml without restarting. A bad file is rejected and changes nothing."""
    st = state(request)
    try:
        diff = st.reload_channels()
    except (ChannelConfigError, OSError) as e:
        raise HTTPException(400, f"{st.settings.channels_file}: {e}") from e
    return {
        "channels": len(st.registry.all()),
        "added": diff.added,
        "removed": diff.removed,
        "changed": diff.changed,
    }


@router.post("/api/channels/{channel_id}/check")
async def check_channel(channel_id: str, request: Request) -> dict:
    """Check now whether the channel's stream is reachable (fetches its playlist only)."""
    st = state(request)
    if st.registry.get(channel_id) is None:
        raise HTTPException(404, "unknown channel")
    return {"id": channel_id, **await st.health.check(channel_id)}


@router.post("/api/channels/{channel_id}/refresh")
async def refresh_channel(channel_id: str, request: Request) -> dict:
    st = state(request)
    if st.registry.get(channel_id) is None:
        raise HTTPException(404, "unknown channel")
    try:
        stream = await st.resolver.resolve(channel_id, force=True)
    except SourceError as e:
        raise HTTPException(502, str(e)) from e
    return {"id": channel_id, "upstream": stream.url}


@router.get("/api/channels/{channel_id}/cast")
async def cast_info(channel_id: str, request: Request) -> dict:
    """What a Chromecast needs to play the channel: an absolute stream URL it can fetch.

    The receiver fetches the stream itself and has no cookie, so when the server has an
    access token the URL carries it (the caller is already signed in, so has it anyway).
    """
    st = state(request)
    ch = st.registry.get(channel_id)
    if ch is None:
        raise HTTPException(404, "unknown channel")
    token = st.settings.access_token
    return {
        "url": absolute(request, f"/stream/{ch.id}/index.m3u8", {"token": token} if token else {}),
        "content_type": "application/x-mpegURL",
        "title": ch.name,
        "logo": logo_url(request, ch),
    }


@router.get("/playlist.m3u")
async def playlist(request: Request, quality: str | None = None) -> Response:
    """``?quality=best`` or ``?quality=720`` makes every stream offer a single quality, for
    ffmpeg-based clients (Jellyfin, Emby) that would otherwise download all of them."""
    st = state(request)
    parse_quality(quality)  # 400 on a bad value
    q = {"quality": quality} if quality else {}
    body = render_m3u(
        st.registry.all(),
        stream_url=lambda ch: absolute(request, f"/stream/{ch.id}/index.m3u8", q),
        logo_url=lambda ch: logo_url(request, ch),
        epg_url=absolute(request, "/epg.xml"),
    )
    return Response(body, media_type="audio/x-mpegurl")


@router.get("/epg.xml")
async def epg_xml(request: Request) -> Response:
    st = state(request)
    body = xmltv.render(
        st.registry.all(),
        st.epg.programs(hours=st.settings.epg_days * 24),
        logo_url=lambda ch: logo_url(request, ch),
    )
    return Response(body, media_type="application/xml")


@router.get("/api/epg/{channel_id}")
async def epg_channel(channel_id: str, request: Request, hours: int = 24) -> list[dict]:
    st = state(request)
    if st.registry.get(channel_id) is None:
        raise HTTPException(404, "unknown channel")
    return [_prog(p) for p in st.epg.programs(channel_id, hours=min(hours, 24 * 7))]
