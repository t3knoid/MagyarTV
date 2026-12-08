from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient

from magyartv.channels import ChannelConfigError, parse_channels
from magyartv.main import create_app

from .conftest import fixture_text

PLAYER = "https://player.mediaklikk.hu/playernew/player.php?video=mtv1live"
UPSTREAM = "https://c202-node62-cdn.connectmedia.hu/1100/a6f95540a87425cf2049d1c8bed6cf76/5a8b8932/"


def test_healthz(client):
    r = client.get("/healthz")
    assert r.status_code == 200 and r.json()["status"] == "ok"


def test_channels_lists_enabled_only(settings, tmp_path):
    # Own channel list, so the test doesn't depend on which real channels are disabled.
    settings.channels_file = tmp_path / "channels.yaml"
    settings.channels_file.write_text(
        "channels:\n"
        "  - {id: shown, name: Shown, number: 1, source: direct, url: 'https://a.hu/x.m3u8'}\n"
        "  - {id: hidden, name: Hidden, number: 2, source: direct, url: 'https://a.hu/y.m3u8',"
        " enabled: false}\n",
        encoding="utf-8",
    )
    with TestClient(create_app(settings, background=False)) as c:
        ids = [ch["id"] for ch in c.get("/api/channels").json()]
        assert ids == ["shown"]
        assert "hidden" not in c.get("/playlist.m3u").text


def test_logo_file_or_url(settings, tmp_path):
    settings.channels_file = tmp_path / "channels.yaml"
    settings.channels_file.write_text(
        "channels:\n"
        "  - {id: a, name: A, source: direct, url: 'https://a.hu/x.m3u8', logo: a.png}\n"
        "  - {id: b, name: B, source: direct, url: 'https://b.hu/x.m3u8',"
        " logo: 'https://b.hu/logo.png'}\n"
        "  - {id: c, name: C, source: direct, url: 'https://c.hu/x.m3u8'}\n",
        encoding="utf-8",
    )
    with TestClient(create_app(settings, background=False)) as c:
        logos = {ch["id"]: ch["logo"] for ch in c.get("/api/channels").json()}
        assert logos == {
            "a": "http://testserver/static/icons/channels/a.png",
            "b": "https://b.hu/logo.png",
            "c": None,
        }
        assert 'tvg-logo="https://b.hu/logo.png"' in c.get("/playlist.m3u").text
        assert '<icon src="https://b.hu/logo.png"' in c.get("/epg.xml").text


@pytest.mark.parametrize("logo", ["../secret.png", "dir/a.png", "ftp://x.hu/a.png", "''", "3"])
def test_logo_rejects_paths_and_other_schemes(logo):
    with pytest.raises(ChannelConfigError, match="logo must be"):
        parse_channels(f"channels:\n  - {{id: a, name: A, source: direct, url: u, logo: {logo}}}\n")


def test_groups_in_api_and_playlist(settings, tmp_path):
    settings.channels_file = tmp_path / "channels.yaml"
    settings.channels_file.write_text(
        "channels:\n"
        "  - {id: a, name: A, source: direct, url: 'https://a.hu/x.m3u8', group: News}\n"
        "  - {id: b, name: B, source: direct, url: 'https://b.hu/x.m3u8',"
        " group: [Culture, Education]}\n"
        "  - {id: c, name: C, source: direct, url: 'https://c.hu/x.m3u8'}\n",
        encoding="utf-8",
    )
    with TestClient(create_app(settings, background=False)) as c:
        groups = {ch["id"]: ch["groups"] for ch in c.get("/api/channels").json()}
        assert groups == {"a": ["News"], "b": ["Culture", "Education"], "c": []}
        m3u = c.get("/playlist.m3u").text
        assert 'tvg-id="a" tvg-name="A" tvg-chno="1" group-title="News"' in m3u
        assert 'group-title="Culture;Education"' in m3u
        assert 'tvg-id="c" tvg-name="C" tvg-chno="3" group-title="Magyar"' in m3u


@pytest.mark.parametrize(
    ("value", "groups"),
    [
        ("News", ("News",)),
        ("'Culture;Education'", ("Culture", "Education")),
        ("[' Sports ', Sports, Kids]", ("Sports", "Kids")),
    ],
)
def test_group_forms(value, groups):
    text = f"channels:\n  - {{id: a, name: A, source: direct, url: u, group: {value}}}\n"
    assert parse_channels(text)[0].groups == groups


@pytest.mark.parametrize("value", ["''", "[]", "3", "{a: b}", "[News, 3]"])
def test_group_rejects_bad_values(value):
    with pytest.raises(ChannelConfigError, match="group must be"):
        parse_channels(
            f"channels:\n  - {{id: a, name: A, source: direct, url: u, group: {value}}}\n"
        )


def _direct(cid: str, url: str) -> str:
    return f"  - {{id: {cid}, name: {cid.upper()}, source: direct, url: '{url}'}}\n"


def test_reload_channels(settings, tmp_path, respx_mock):
    f = settings.channels_file = tmp_path / "channels.yaml"
    f.write_text(
        "channels:\n" + _direct("a", "https://a.hu/1.m3u8") + _direct("b", "https://b.hu/x.m3u8"),
        encoding="utf-8",
    )
    respx_mock.get("https://a.hu/1.m3u8").respond(200, text="#EXTM3U\n")
    respx_mock.get("https://a.hu/2.m3u8").respond(200, text="#EXTM3U\n")
    with TestClient(create_app(settings, background=False)) as c:
        assert c.post("/api/channels/a/refresh").json()["upstream"] == "https://a.hu/1.m3u8"

        # a's URL changes, b goes, c arrives.
        f.write_text(
            "channels:\n"
            + _direct("a", "https://a.hu/2.m3u8")
            + _direct("c", "https://c.hu/x.m3u8"),
            encoding="utf-8",
        )
        r = c.post("/api/channels/reload")
        assert r.status_code == 200
        assert r.json() == {"channels": 2, "added": ["c"], "removed": ["b"], "changed": ["a"]}
        assert [ch["id"] for ch in c.get("/api/channels").json()] == ["a", "c"]
        assert c.get("/stream/b/index.m3u8").status_code == 404
        # The cached URL for a was dropped, so the stream now comes from the new one.
        assert c.get("/stream/a/index.m3u8").status_code == 200
        assert respx_mock.calls.last.request.url == "https://a.hu/2.m3u8"

        # Nothing changed: an empty diff.
        assert c.post("/api/channels/reload").json()["changed"] == []


def test_reload_channels_rejects_bad_file(settings, tmp_path):
    f = settings.channels_file = tmp_path / "channels.yaml"
    f.write_text("channels:\n" + _direct("a", "https://a.hu/1.m3u8"), encoding="utf-8")
    with TestClient(create_app(settings, background=False)) as c:
        f.write_text("channels:\n" + _direct("a", "x") + _direct("a", "y"), encoding="utf-8")
        r = c.post("/api/channels/reload")
        assert r.status_code == 400
        assert "duplicate channel id 'a'" in r.json()["detail"]
        f.unlink()
        assert c.post("/api/channels/reload").status_code == 400
        assert [ch["id"] for ch in c.get("/api/channels").json()] == ["a"]


def test_playlist(client):
    r = client.get("/playlist.m3u")
    assert r.status_code == 200
    assert r.text.startswith("#EXTM3U")
    assert "http://testserver/stream/m1/index.m3u8" in r.text
    assert 'url-tvg="http://testserver/epg.xml"' in r.text


def test_epg_xml_empty(client):
    r = client.get("/epg.xml")
    assert r.status_code == 200 and b'<channel id="m1">' in r.content


def test_static_ui(client):
    assert "MagyarTV" in client.get("/").text
    assert client.get("/static/vendor/hls.min.js").status_code == 200
    assert client.get("/sw.js").status_code == 200


def test_stream_proxy_end_to_end(client, respx_mock):
    respx_mock.get(PLAYER).mock(
        return_value=httpx.Response(200, text=fixture_text("mediaklikk_player_jw.html"))
    )
    respx_mock.get(UPSTREAM + "index.m3u8?v=5i").mock(
        return_value=httpx.Response(200, text=fixture_text("master.m3u8"))
    )
    respx_mock.get(UPSTREAM + "02.m3u8").mock(
        return_value=httpx.Response(200, text=fixture_text("media.m3u8"))
    )
    seg = respx_mock.get(UPSTREAM + "seg100.ts").mock(
        return_value=httpx.Response(
            200, content=b"TS" * 100, headers={"content-type": "video/mp2t"}
        )
    )

    master = client.get("/stream/m1/index.m3u8")
    assert master.status_code == 200
    assert master.headers["content-type"].startswith("application/vnd.apple.mpegurl")
    variant_urls = [line for line in master.text.splitlines() if line.startswith("/stream/")]
    assert len(variant_urls) == 2

    media = client.get(variant_urls[1])
    assert media.status_code == 200
    seg_url = next(
        line
        for line in media.text.splitlines()
        if "seg100" not in line and line.startswith("/stream/m1/segment")
    )
    body = client.get(seg_url)
    assert body.status_code == 200 and body.content == b"TS" * 100
    assert seg.calls.last.request.headers["referer"] == "https://player.mediaklikk.hu/"


def test_stream_rejects_bad_signature(client):
    r = client.get("/stream/m1/segment", params={"u": "aHR0cDovL2V2aWwvYQ", "s": "nope"})
    assert r.status_code == 403


def test_unknown_channel(client):
    assert client.get("/stream/nope/index.m3u8").status_code == 404


def test_schedule_crud(client):
    r = client.post(
        "/api/schedules",
        json={
            "channel_id": "m1",
            "title": "Híradó",
            "start_time": "19:30",
            "duration_minutes": 30,
            "weekdays": ["mon", "fri"],
        },
    )
    assert r.status_code == 201, r.text
    s = r.json()
    assert s["weekdays"] == ["mon", "fri"] and s["next_start"]
    assert len(client.get("/api/schedules").json()) == 1
    assert client.delete(f"/api/schedules/{s['id']}").status_code == 204
    assert client.get("/api/schedules").json() == []


@pytest.mark.parametrize(
    "payload",
    [
        {"channel_id": "nope", "start_time": "19:30", "duration_minutes": 30},
        {"channel_id": "m1", "start_time": "garbage", "duration_minutes": 30},
        {"channel_id": "m1", "start_time": "19:30", "duration_minutes": 0},
        {"channel_id": "m1", "start_time": "19:30", "duration_minutes": 5, "weekdays": ["xyz"]},
    ],
)
def test_schedule_validation(client, payload):
    assert client.post("/api/schedules", json=payload).status_code in (404, 422)


def test_recorder_available(client):
    assert client.get("/api/recorder").json() == {"available": True, "detail": None}
    assert client.get("/healthz").json()["ffmpeg"] is True


def test_recording_blocked_without_ffmpeg(settings, tmp_path):
    settings.ffmpeg_path = str(tmp_path / "no-such-ffmpeg")
    with TestClient(create_app(settings, background=False)) as c:
        r = c.get("/api/recorder").json()
        assert r["available"] is False and "MAGYARTV_FFMPEG_PATH" in r["detail"]
        assert c.get("/healthz").json()["ffmpeg"] is False
        now = {"channel_id": "m1", "duration_minutes": 5}
        assert c.post("/api/recordings", json=now).status_code == 503
        sched = {"channel_id": "m1", "start_time": "19:30", "duration_minutes": 5}
        assert c.post("/api/schedules", json=sched).status_code == 503
        # Listing existing schedules and recordings still works.
        assert c.get("/api/schedules").status_code == 200
        assert c.get("/api/recordings").status_code == 200


def test_auth_token(settings):
    settings.access_token = "s3cret"
    app = create_app(settings, background=False)
    with TestClient(app) as c:
        assert c.get("/healthz").status_code == 200
        assert c.get("/api/channels").status_code == 401
        assert c.get("/api/channels", headers={"Authorization": "Bearer s3cret"}).status_code == 200
        pl = c.get("/playlist.m3u?token=s3cret")
        assert pl.status_code == 200
        stream_line = next(line for line in pl.text.splitlines() if "/stream/m1/" in line)
        assert parse_qs(urlparse(stream_line).query)["token"] == ["s3cret"]
        r = c.get(
            "/login", params={"token": "s3cret", "next": "//evil.com"}, follow_redirects=False
        )
        assert r.status_code == 303 and r.headers["location"] == "/"
        assert c.get("/api/channels").status_code == 200  # cookie now set
        assert c.get("/login", params={"token": "wrong"}).status_code == 401


def test_quality_single_variant(settings, tmp_path, respx_mock):
    settings.channels_file = tmp_path / "channels.yaml"
    settings.channels_file.write_text(
        "channels:\n" + _direct("mt", "https://cdn.example.com/m1/index.m3u8"), encoding="utf-8"
    )
    respx_mock.get("https://cdn.example.com/m1/index.m3u8").respond(
        200, text=fixture_text("master_audio.m3u8")
    )
    with TestClient(create_app(settings, background=False)) as c:
        full = c.get("/stream/mt/index.m3u8").text
        assert full.count("#EXT-X-STREAM-INF") == 3 and "SUBTITLES" in full

        one = c.get("/stream/mt/index.m3u8?quality=720").text
        assert one.count("#EXT-X-STREAM-INF") == 1 and "1280x720" in one
        assert "TYPE=AUDIO" in one and "SUBTITLES" not in one
        assert "/stream/mt/playlist?" in one  # still proxied and signed

        assert c.get("/stream/mt/index.m3u8?quality=best").text.count("1920x1080") == 1
        assert c.get("/stream/mt/index.m3u8?quality=hd").status_code == 400

        m3u = c.get("/playlist.m3u?quality=best").text
        assert "http://testserver/stream/mt/index.m3u8?quality=best" in m3u
        assert c.get("/playlist.m3u?quality=0").status_code == 400


def test_cast_info(settings, tmp_path):
    settings.channels_file = tmp_path / "channels.yaml"
    settings.channels_file.write_text(
        "channels:\n" + _direct("c1", "https://c.hu/live.m3u8"), encoding="utf-8"
    )
    with TestClient(create_app(settings, background=False)) as c:
        info = c.get("/api/channels/c1/cast").json()
        assert info["url"] == "http://testserver/stream/c1/index.m3u8"
        assert info["content_type"] == "application/x-mpegURL"
        assert info["title"] == "C1"
        assert c.get("/api/channels/nope/cast").status_code == 404

    # A Chromecast has no cookie: with an access token the URL must carry it.
    settings.access_token = "secret"
    with TestClient(create_app(settings, background=False)) as c:
        assert c.get("/api/channels/c1/cast").status_code == 401
        c.cookies.set("magyartv_token", "secret")
        url = c.get("/api/channels/c1/cast").json()["url"]
        assert url == "http://testserver/stream/c1/index.m3u8?token=secret"


def test_stream_cors_for_cast_receivers(settings, tmp_path, respx_mock):
    settings.channels_file = tmp_path / "channels.yaml"
    settings.channels_file.write_text(
        "channels:\n" + _direct("c1", "https://c.hu/live.m3u8"), encoding="utf-8"
    )
    respx_mock.get("https://c.hu/live.m3u8").respond(
        200, text="#EXTM3U\n#EXT-X-TARGETDURATION:6\n#EXTINF:6,\ns1.ts\n"
    )
    settings.access_token = "secret"
    with TestClient(create_app(settings, background=False)) as c:
        r = c.get("/stream/c1/index.m3u8?token=secret")
        assert r.status_code == 200
        assert r.headers["access-control-allow-origin"] == "*"
        # Preflight answers without the token and returns nothing.
        preflight = {"Origin": "https://x", "Access-Control-Request-Headers": "range"}
        pre = c.options("/stream/c1/segment.ts", headers=preflight)
        assert pre.status_code == 204 and pre.content == b""
        assert "Range" in pre.headers["access-control-allow-headers"]
        # Errors still carry the header, so the receiver can see them, and auth still applies.
        assert c.get("/stream/c1/index.m3u8").status_code == 401
        assert c.get("/stream/c1/index.m3u8").headers["access-control-allow-origin"] == "*"
        # Other routes stay same-origin.
        assert "access-control-allow-origin" not in c.get("/healthz").headers


def test_app_files_revalidate(client):
    # Browsers must not keep running an old app.js after the server is updated.
    for path in ("/", "/sw.js", "/static/app.js", "/static/styles.css"):
        r = client.get(path)
        assert r.status_code == 200, path
        assert r.headers["cache-control"] == "no-cache", path
    etag = client.get("/static/app.js").headers["etag"]
    assert client.get("/static/app.js", headers={"If-None-Match": etag}).status_code == 304
    assert "cache-control" not in client.get("/api/channels").headers
