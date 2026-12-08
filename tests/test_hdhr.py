"""HDHomeRun emulation: discovery, lineup, token-in-path access, and the MPEG-TS tuner.

The tuner runs a fake ffmpeg (a Python script) so no real ffmpeg or network is needed.
"""

import sys

import pytest
from fastapi.testclient import TestClient

from magyartv.main import create_app
from magyartv.tuner import Tuner

CHANNELS = (
    "channels:\n"
    "  - {id: hd1, name: HD One, number: 5, hd: true, source: direct,"
    " url: 'https://hd.hu/live.m3u8'}\n"
    "  - {id: sd1, name: SD One, number: 7, source: direct, url: 'https://sd.hu/live.m3u8'}\n"
)
MEDIA = "#EXTM3U\n#EXT-X-TARGETDURATION:6\n#EXTINF:6,\ns1.ts\n"

# Env knobs: FAIL=1 prints "boom" to stderr and exits 1 without output.
FAKE_FFMPEG = """\
import os, sys
if os.environ.get("FAIL"):
    print("boom", file=sys.stderr)
    sys.exit(1)
out = sys.stdout.buffer
for _ in range(3):
    out.write(b"G" * 188)
    out.flush()
"""


@pytest.fixture
def hdhr_settings(settings, tmp_path):
    settings.channels_file = tmp_path / "channels.yaml"
    settings.channels_file.write_text(CHANNELS, encoding="utf-8")
    settings.hdhr_device_id = "1234ABCD"
    return settings


@pytest.fixture
def fake_ffmpeg(hdhr_settings, tmp_path, monkeypatch):
    ff = tmp_path / "fake_ffmpeg.py"
    ff.write_text(FAKE_FFMPEG)
    # ffmpeg_path stays sys.executable (from conftest) so the "is ffmpeg installed?" check
    # passes; the command then runs the fake script in its place.
    real_cmd = Tuner._cmd
    monkeypatch.setattr(
        Tuner, "_cmd", lambda self, *a: [sys.executable, str(ff), *real_cmd(self, *a)[1:]]
    )
    return ff


def test_discover_and_lineup(hdhr_settings):
    with TestClient(create_app(hdhr_settings, background=False)) as c:
        d = c.get("/discover.json").json()
        assert d["DeviceID"] == "1234ABCD"
        assert d["FriendlyName"] == "MagyarTV"
        assert d["TunerCount"] == 4
        assert d["BaseURL"] == "http://testserver"
        assert d["LineupURL"] == "http://testserver/lineup.json"

        assert c.get("/lineup.json").json() == [
            {
                "GuideNumber": "5",
                "GuideName": "HD One",
                "URL": "http://testserver/tuner/hd1",
                "HD": 1,
            },
            {"GuideNumber": "7", "GuideName": "SD One", "URL": "http://testserver/tuner/sd1"},
        ]
        assert c.get("/lineup_status.json").json()["ScanInProgress"] == 0
        assert c.post("/lineup.post?scan=start").status_code == 200
        xml = c.get("/device.xml").text
        assert "<UDN>uuid:1234ABCD</UDN>" in xml
        assert "<URLBase>http://testserver</URLBase>" in xml


def test_device_id_is_stable_without_setting(hdhr_settings):
    hdhr_settings.hdhr_device_id = None
    with TestClient(create_app(hdhr_settings, background=False)) as c:
        first = c.get("/discover.json").json()["DeviceID"]
    with TestClient(create_app(hdhr_settings, background=False)) as c:
        assert c.get("/discover.json").json()["DeviceID"] == first
    assert len(first) == 8 and int(first, 16) >= 0


def test_token_in_path(hdhr_settings):
    hdhr_settings.access_token = "secret"
    with TestClient(create_app(hdhr_settings, background=False)) as c:
        assert c.get("/discover.json").status_code == 401
        assert c.get("/hdhr/wrong/discover.json").status_code == 404

        d = c.get("/hdhr/secret/discover.json").json()
        assert d["BaseURL"] == "http://testserver/hdhr/secret"
        assert d["LineupURL"] == "http://testserver/hdhr/secret/lineup.json"
        urls = [e["URL"] for e in c.get("/hdhr/secret/lineup.json").json()]
        assert urls == [
            "http://testserver/hdhr/secret/tuner/hd1",
            "http://testserver/hdhr/secret/tuner/sd1",
        ]

        # The root routes still work with the token given the usual ways.
        r = c.get("/lineup.json?token=secret").json()
        assert r[0]["URL"] == "http://testserver/tuner/hd1?token=secret"


def test_path_prefix_needs_an_access_token(hdhr_settings):
    with TestClient(create_app(hdhr_settings, background=False)) as c:
        assert c.get("/hdhr/anything/discover.json").status_code == 404


def test_disabled(hdhr_settings):
    hdhr_settings.hdhr_enabled = False
    with TestClient(create_app(hdhr_settings, background=False)) as c:
        assert c.get("/discover.json").status_code == 404
        assert c.get("/tuner/hd1").status_code == 404


def test_tuner_streams_mpegts(hdhr_settings, fake_ffmpeg, respx_mock):
    respx_mock.get("https://hd.hu/live.m3u8").respond(200, text=MEDIA)
    app = create_app(hdhr_settings, background=False)
    with TestClient(app) as c:
        r = c.get("/tuner/hd1")
        assert r.status_code == 200
        assert r.headers["content-type"] == "video/mp2t"
        assert r.content == b"G" * 188 * 3
        assert app.state.mtv.tuner.active == {}  # ffmpeg ended and was cleaned up


def test_tuner_failure_reports_ffmpeg_error(hdhr_settings, fake_ffmpeg, respx_mock, monkeypatch):
    monkeypatch.setenv("FAIL", "1")
    route = respx_mock.get("https://hd.hu/live.m3u8").respond(200, text=MEDIA)
    with TestClient(create_app(hdhr_settings, background=False)) as c:
        r = c.get("/tuner/hd1")
        assert r.status_code == 502
        assert "boom" in r.json()["detail"]
    assert route.call_count == 2  # retried once with a freshly resolved URL


def test_tuner_errors(hdhr_settings, fake_ffmpeg):
    with TestClient(create_app(hdhr_settings, background=False)) as c:
        assert c.get("/tuner/nope").status_code == 404
    hdhr_settings.hdhr_tuners = 0
    with TestClient(create_app(hdhr_settings, background=False)) as c:
        r = c.get("/tuner/hd1")
        assert r.status_code == 503
        assert "tuners are in use" in r.json()["detail"]


def test_tuner_without_ffmpeg(hdhr_settings):
    hdhr_settings.ffmpeg_path = "no-such-ffmpeg-here"
    with TestClient(create_app(hdhr_settings, background=False)) as c:
        r = c.get("/tuner/hd1")
        assert r.status_code == 503
        assert "ffmpeg not found" in r.json()["detail"]


def test_xmltv_lists_channel_numbers(hdhr_settings):
    with TestClient(create_app(hdhr_settings, background=False)) as c:
        xml = c.get("/epg.xml").text
    assert "<display-name>5</display-name>" in xml
