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


MEDIA = "#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:6\n#EXTINF:6,\ns1.ts\n"
EMPTY = "#EXTM3U\n#EXT-X-VERSION:3\n"  # what some servers send for a channel that's off air


def _mock(respx_mock):
    respx_mock.get("https://up.hu/live.m3u8").respond(200, text=MEDIA)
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


# --- HD detection ----------------------------------------------------------------------------

HD_CHANNELS = (
    "channels:\n"
    "  - {id: fhd, name: FHD, source: direct, url: 'https://fhd.hu/master.m3u8'}\n"
    "  - {id: sd, name: SD, source: direct, url: 'https://sd.hu/master.m3u8'}\n"
    "  - {id: media, name: Media, source: direct, url: 'https://media.hu/live.m3u8'}\n"
    "  - {id: forced, name: Forced, source: direct, url: 'https://sd.hu/master.m3u8', hd: true}\n"
)


def _master(*resolutions: str) -> str:
    lines = ["#EXTM3U"]
    for i, res in enumerate(resolutions):
        lines += [f"#EXT-X-STREAM-INF:BANDWIDTH={(i + 1) * 1000000},RESOLUTION={res}", f"v{i}.m3u8"]
    return "\n".join(lines) + "\n"


def test_max_height():
    from magyartv.hls import max_height

    from .conftest import fixture_text

    assert max_height(fixture_text("master.m3u8")) == 720
    assert max_height(_master("640x360", "1920x1080", "1280x720")) == 1080
    assert max_height(fixture_text("media.m3u8")) is None
    assert max_height("#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=5000000\nv.m3u8\n") is None


def test_hd_in_channel_list(settings, tmp_path, respx_mock):
    respx_mock.get("https://fhd.hu/master.m3u8").respond(200, text=_master("640x360", "1920x1080"))
    respx_mock.get("https://sd.hu/master.m3u8").respond(200, text=_master("1024x576"))
    respx_mock.get("https://media.hu/live.m3u8").respond(
        200, text="#EXTM3U\n#EXT-X-TARGETDURATION:6\n#EXTINF:6,\ns1.ts\n"
    )
    settings.channels_file = tmp_path / "channels.yaml"
    settings.channels_file.write_text(HD_CHANNELS, encoding="utf-8")
    with TestClient(create_app(settings, background=False)) as c:

        def hd():
            return {ch["id"]: (ch["hd"], ch["height"]) for ch in c.get("/api/channels").json()}

        # Before any check only the channels.yaml override is known.
        assert hd() == {
            "fhd": (None, None),
            "sd": (None, None),
            "media": (None, None),
            "forced": (True, None),
        }
        for cid in ("fhd", "sd", "media", "forced"):
            c.post(f"/api/channels/{cid}/check")
        assert hd() == {
            "fhd": (True, 1080),
            "sd": (False, 576),
            "media": (None, None),  # a media playlist doesn't say; the player finds out
            "forced": (True, 576),
        }


def test_proxy_notes_resolution(settings, tmp_path, respx_mock):
    respx_mock.get("https://fhd.hu/master.m3u8").respond(200, text=_master("1280x720"))
    settings.channels_file = tmp_path / "channels.yaml"
    settings.channels_file.write_text(HD_CHANNELS, encoding="utf-8")
    with TestClient(create_app(settings, background=False)) as c:
        assert c.get("/stream/fhd/index.m3u8").status_code == 200
        fhd = next(ch for ch in c.get("/api/channels").json() if ch["id"] == "fhd")
        assert (fhd["hd"], fhd["height"]) == (True, 720)


@pytest.mark.parametrize("value", ["maybe", "1", "'true'"])
def test_hd_must_be_boolean(value):
    from magyartv.channels import ChannelConfigError

    with pytest.raises(ChannelConfigError, match="hd must be"):
        parse_channels(f"channels:\n  - {{id: a, name: A, source: direct, url: u, hd: {value}}}\n")


# --- empty playlists ---------------------------------------------------------------------------


def test_playlist_problem():
    from magyartv.health import playlist_problem

    from .conftest import fixture_text

    assert playlist_problem(MEDIA) is None
    assert playlist_problem(fixture_text("master.m3u8")) is None
    assert playlist_problem(EMPTY) == "empty playlist (no qualities or segments)"
    assert playlist_problem("<html>nope</html>") == "not an HLS playlist"


def test_empty_playlist_is_down(settings, tmp_path, respx_mock):
    respx_mock.get("https://empty.hu/live.m3u8").respond(200, text=EMPTY)
    settings.channels_file = tmp_path / "channels.yaml"
    settings.channels_file.write_text(
        "channels:\n  - {id: empty, name: E, source: direct, url: 'https://empty.hu/live.m3u8'}\n",
        encoding="utf-8",
    )
    with TestClient(create_app(settings, background=False)) as c:
        r = c.post("/api/channels/empty/check").json()
        assert (r["status"], r["detail"]) == ("down", "empty playlist (no qualities or segments)")
        # Watching it doesn't turn it green either; the playlist still goes to the player.
        c.post("/api/channels/empty/check")
        assert c.get("/stream/empty/index.m3u8").status_code == 200
        assert _health(c)["empty"] == "down"
