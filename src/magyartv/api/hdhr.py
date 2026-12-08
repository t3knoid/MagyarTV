"""HDHomeRun emulation: lets Plex, Emby and Jellyfin add this server as a network tuner.

Clients fetch ``/discover.json`` from the address you give them, then the lineup, then
play each channel's ``URL``: a continuous MPEG-TS stream from ``tuner.Tuner``.

The routes exist twice. At the root they use the normal auth (fine with no access token,
or for clients that can send ``?token=``). Under ``/hdhr/{token}`` the token is part of
the path, for clients such as Plex that only take an address and append paths to it.
"""

from __future__ import annotations

import hashlib
import socket
from xml.sax.saxutils import escape

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask

from ..hls import HD_HEIGHT
from ..resolver import UnknownChannel
from ..sources import SourceError
from ..tuner import TuneFailed, TunerBusy
from .deps import absolute, state, token_ok

router = APIRouter(tags=["hdhomerun"])


def require_path_token(token: str, request: Request) -> None:
    if not state(request).settings.access_token or not token_ok(state(request).settings, token):
        raise HTTPException(404)  # don't confirm the prefix exists to someone guessing


def device_id(request: Request) -> str:
    st = state(request)
    if st.settings.hdhr_device_id:
        return st.settings.hdhr_device_id
    seed = f"{socket.gethostname()}|{st.settings.channels_file.resolve()}"
    return hashlib.sha1(seed.encode()).hexdigest()[:8].upper()


def _url(request: Request, path: str) -> str:
    """An absolute URL under the base the client used: /hdhr/{token} or the root."""
    token = request.path_params.get("token")
    if token is None:
        return absolute(request, path)
    return f"{str(request.base_url).rstrip('/')}/hdhr/{token}{path}"


def _base(request: Request) -> str:
    """BaseURL: clients append paths to it, so it never carries a query string."""
    token = request.path_params.get("token")
    base = str(request.base_url).rstrip("/")
    return f"{base}/hdhr/{token}" if token is not None else base


@router.get("/discover.json")
async def discover(request: Request) -> dict:
    st = state(request)
    return {
        "FriendlyName": st.settings.hdhr_name,
        "Manufacturer": "Silicondust",
        "ModelNumber": "HDTC-2US",
        "FirmwareName": "hdhomeruntc_atsc",
        "FirmwareVersion": "20200101",
        "DeviceID": device_id(request),
        "DeviceAuth": "magyartv",
        "TunerCount": st.settings.hdhr_tuners,
        "BaseURL": _base(request),
        "LineupURL": _url(request, "/lineup.json"),
    }


@router.get("/lineup_status.json")
async def lineup_status() -> dict:
    return {"ScanInProgress": 0, "ScanPossible": 1, "Source": "Cable", "SourceList": ["Cable"]}


@router.post("/lineup.post")
async def lineup_post() -> Response:
    return Response(status_code=200)  # "scan for channels": the lineup is always current


@router.get("/lineup.json")
async def lineup(request: Request) -> list[dict]:
    st = state(request)
    out = []
    for ch in st.registry.all():
        height = st.health.height(ch.id)
        hd = ch.hd if ch.hd is not None else bool(height and height >= HD_HEIGHT)
        entry = {
            "GuideNumber": str(ch.number),
            "GuideName": ch.name,
            "URL": _url(request, f"/tuner/{ch.id}"),
        }
        if hd:
            entry["HD"] = 1
        out.append(entry)
    return out


@router.get("/device.xml")
async def device_xml(request: Request) -> Response:
    st = state(request)
    body = f"""<?xml version="1.0" encoding="UTF-8"?>
<root xmlns="urn:schemas-upnp-org:device-1-0">
  <URLBase>{escape(_base(request))}</URLBase>
  <specVersion><major>1</major><minor>0</minor></specVersion>
  <device>
    <deviceType>urn:schemas-upnp-org:device:MediaServer:1</deviceType>
    <friendlyName>{escape(st.settings.hdhr_name)}</friendlyName>
    <manufacturer>Silicondust</manufacturer>
    <modelName>HDTC-2US</modelName>
    <modelNumber>HDTC-2US</modelNumber>
    <serialNumber></serialNumber>
    <UDN>uuid:{device_id(request)}</UDN>
  </device>
</root>
"""
    return Response(body, media_type="application/xml")


@router.get("/tuner/{channel_id}")
async def tune(channel_id: str, request: Request) -> Response:
    """The channel as continuous MPEG-TS (ffmpeg stream copy), until the client hangs up."""
    st = state(request)
    if not st.recorder.ffmpeg_available():
        raise HTTPException(503, f"ffmpeg not found ({st.settings.ffmpeg_path})")
    try:
        tuned = await st.tuner.open(channel_id)
    except UnknownChannel as e:
        raise HTTPException(404, "unknown channel") from e
    except TunerBusy as e:
        raise HTTPException(503, str(e)) from e
    except SourceError as e:
        st.health.record(channel_id, False, f"could not resolve: {e}")
        raise HTTPException(502, f"could not resolve stream: {e}") from e
    except TuneFailed as e:
        raise HTTPException(502, f"ffmpeg could not read the stream: {e}") from e
    except NotImplementedError as e:
        # Windows: uvicorn --reload runs a selector event loop, which can't start processes.
        raise HTTPException(503, "can't start ffmpeg here; on Windows run without --reload") from e
    return StreamingResponse(
        tuned.body(),
        media_type="video/mp2t",
        headers={"Cache-Control": "no-cache"},
        background=BackgroundTask(tuned.close),
    )
