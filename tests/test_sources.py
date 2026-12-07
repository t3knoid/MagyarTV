import httpx
import pytest
import respx

from magyartv.models import Channel
from magyartv.sources import SourceError
from magyartv.sources.html_video import HtmlVideoSource, extract_video_src
from magyartv.sources.mediaklikk import REFERER, MediaklikkSource, extract_stream_url

from .conftest import fixture_text


def test_mediaklikk_jw_player_config():
    url = extract_stream_url(fixture_text("mediaklikk_player_jw.html"))
    assert url == (
        "https://c202-node62-cdn.connectmedia.hu/1100/"
        "a6f95540a87425cf2049d1c8bed6cf76/5a8b8932/index.m3u8?v=5i"
    )


def test_mediaklikk_legacy_index_line():
    url = extract_stream_url(fixture_text("mediaklikk_player_2018.html"))
    assert url.startswith("https://c401-node62-cdn.connectmedia.hu/1101/")
    assert url.endswith("/index.m3u8")


def test_mediaklikk_no_stream():
    with pytest.raises(SourceError):
        extract_stream_url("<html><script>var x = 1;</script></html>")


def test_html_video_source_tag():
    page = "http://www.hatoscsatorna.hu/livetv.php"
    url = extract_video_src(fixture_text("hatoscsatorna_livetv.html"), page)
    assert url == "http://87.229.77.131:8081/Hatoscsatorna/livestream/playlist.m3u8"


def test_html_video_relative_src():
    assert (
        extract_video_src('<video src="/live/x.m3u8">', "https://a.hu/tv/page.php")
        == "https://a.hu/live/x.m3u8"
    )


@respx.mock
async def test_mediaklikk_sends_referer():
    route = respx.get("https://player.mediaklikk.hu/playernew/player.php?video=mtv1live").mock(
        return_value=httpx.Response(200, text=fixture_text("mediaklikk_player_jw.html"))
    )
    ch = Channel(id="m1", name="M1", number=1, source="mediaklikk", options={"video": "mtv1live"})
    async with httpx.AsyncClient() as c:
        stream = await MediaklikkSource(c).resolve(ch)
    assert route.calls.last.request.headers["referer"] == REFERER
    assert stream.headers == {"Referer": REFERER}
    assert stream.url.endswith("index.m3u8?v=5i")


@respx.mock
async def test_source_http_error_is_source_error():
    respx.get("http://x.hu/live").mock(return_value=httpx.Response(503))
    ch = Channel(
        id="x", name="X", number=1, source="html_video", options={"page": "http://x.hu/live"}
    )
    async with httpx.AsyncClient() as c:
        with pytest.raises(SourceError):
            await HtmlVideoSource(c).resolve(ch)


async def test_missing_option():
    ch = Channel(id="x", name="X", number=1, source="mediaklikk")
    async with httpx.AsyncClient() as c:
        with pytest.raises(SourceError, match="video"):
            await MediaklikkSource(c).resolve(ch)
