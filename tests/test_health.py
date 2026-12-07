"""Stream availability checks: the checker itself, the API, and what the proxy reports."""

import httpx
import pytest
from fastapi.testclient import TestClient

from magyartv.channels import ChannelRegistry, parse_channels
from magyartv.health import HealthChecker
from magyartv.main import create_app
from magyartv.resolver import Resolver

CHANNELS = (
    "channels:\n"
    "  - {id: up, name: Up, source: direct, url: 'https://up.hu/live.m3u8'}\n"
    "  - {id: gone, name: Gone, source: direct, url: 'https://gone.hu/live.m3u8'}\n"
    "  - {id: slow, name: Slow, source: direct, url: 'https://slow.hu/live.m3u8'}\n"
    "  - {id: html, name: Html, source: direct, url: 'https://html.hu/live.m3u8'}\n"
    "  - {id: off, name: Off, source: direct, url: 'https://off.hu/x.m3u8', enabled: false}\n"
)


def _mock(respx_mock):
    respx_mock.get("https://up.hu/live.m3u8").respond(200, text="#EXTM3U\n#EXT-X-VERSION:3\n")
    respx_mock.get("https://gone.hu/live.m3u8").respond(404)
    respx_mock.get("https://slow.hu/live.m3u8").mock(side_effect=httpx.ConnectTimeout("slow"))
    respx_mock.get("https://html.hu/live.m3u8").respond(200, text="<html>geo-blocked</html>")


@pytest.fixture
def checker():
    registry = ChannelRegistry(parse_channels(CHANNELS))

    async def make():
        client = httpx.AsyncClient()
        return HealthChecker(registry, Resolver(registry, client, 60), client, timeout=3), client

    return make


async def test_check_all(checker, respx_mock):
    _mock(respx_mock)
    hc, client = await checker()
    async with client:
        assert hc.get("up")["status"] == "unknown"
        await hc.check_all()
    status = {i: hc.get(i) for i in ("up", "gone", "slow", "html", "off")}
    assert status["up"]["status"] == "ok" and status["up"]["detail"] is None
    assert status["gone"] == {**status["gone"], "status": "down", "detail": "upstream returned 404"}
    assert status["slow"]["detail"] == "no answer within 3 s"
    assert status["html"]["detail"] == "not an HLS playlist"
    assert status["off"]["status"] == "unknown"  # disabled channels aren't checked
    assert hc.summary() | {"last_round": None} == {
        "ok": 1,
        "down": 3,
        "unknown": 0,
        "last_round": None,
    }
    assert hc.last_round is not None


async def test_record_and_forget(checker):
    hc, client = await checker()
    async with client:
        hc.record("up", False, "boom")
        assert hc.get("up")["status"] == "down"
        hc.record("up", True, "ignored when ok")
        assert hc.get("up") | {"checked_at": None} == {
            "status": "ok",
            "detail": None,
            "checked_at": None,
        }
        hc.forget("up")
        assert hc.get("up")["status"] == "unknown"


@pytest.fixture
def app_client(settings, tmp_path):
    settings.channels_file = tmp_path / "channels.yaml"
    settings.channels_file.write_text(CHANNELS, encoding="utf-8")
    with TestClient(create_app(settings, background=False)) as c:
        yield c


def _health(c):
    return {ch["id"]: ch["health"]["status"] for ch in c.get("/api/channels").json()}


def test_check_endpoint_and_channel_list(app_client, respx_mock):
    _mock(respx_mock)
    c = app_client
    assert set(_health(c).values()) == {"unknown"}
    r = c.post("/api/channels/gone/check")
    assert r.status_code == 200
    assert r.json() | {"checked_at": None} == {
        "id": "gone",
        "status": "down",
        "detail": "upstream returned 404",
        "checked_at": None,
    }
    assert c.post("/api/channels/up/check").json()["status"] == "ok"
    assert _health(c) == {"up": "ok", "gone": "down", "slow": "unknown", "html": "unknown"}
    assert c.post("/api/channels/nope/check").status_code == 404
    assert c.get("/healthz").json()["streams"] | {"last_round": None} == {
        "ok": 1,
        "down": 1,
        "unknown": 2,
        "last_round": None,
    }


def test_proxy_reports_what_it_sees(app_client, respx_mock):
    _mock(respx_mock)
    c = app_client
    assert c.get("/stream/gone/index.m3u8").status_code == 502
    assert c.get("/stream/slow/index.m3u8").status_code == 502
    assert c.get("/stream/up/index.m3u8").status_code == 200
    assert _health(c) == {"up": "ok", "gone": "down", "slow": "down", "html": "unknown"}


def test_reload_forgets_changed_channels(app_client, settings, respx_mock):
    _mock(respx_mock)
    c = app_client
    c.post("/api/channels/gone/check")
    settings.channels_file.write_text(
        CHANNELS.replace("https://gone.hu/live.m3u8", "https://up.hu/live.m3u8"), encoding="utf-8"
    )
    assert c.post("/api/channels/reload").json()["changed"] == ["gone"]
    assert _health(c)["gone"] == "unknown"
