import re

import httpx
import pytest
import respx

from magyartv.channels import load_channels
from magyartv.models import Channel
from magyartv.sources import SourceError
from magyartv.sources.html_video import HtmlVideoSource, extract_video_src
from magyartv.sources.mediaklikk import REFERER, MediaklikkSource, extract_stream_url

from .conftest import FIXTURES, ROOT, fixture_text

# Real player pages captured from player.mediaklikk.hu (see tests/fixtures/README.md).
MEDIAKLIKK_VIDEOS = [
    c.options["video"]
    for c in load_channels(ROOT / "channels.yaml")
    if c.source == "mediaklikk"  # disabled channels too, so they're ready to re-enable
]
# Shape of a live URL: CDN node / channel / signed hash / expiry / index.m3u8?v=...ip:<viewer>
LIVE_URL = re.compile(
    r"^https://c\d+-node\d+-cdn\.connectmedia\.hu/\d+/[0-9a-f]{32}/[0-9a-f]+/index\.m3u8\?v=\S+$"
)


def live_page(video: str) -> str:
    """Newest saved real page for one mediaklikk `video` id."""
    pages = sorted(FIXTURES.glob(f"mediaklikk_player_{video}_*.html"))
    assert pages, f"no real player page saved for {video}; see tests/fixtures/README.md"
    return pages[-1].read_text(encoding="utf-8")


@pytest.mark.parametrize("video", MEDIAKLIKK_VIDEOS)
def test_mediaklikk_live_page(video):
    url = extract_stream_url(live_page(video))
    assert LIVE_URL.match(url), url
    assert "\\" not in url  # JSON escaping (\/) undone


def test_mediaklikk_live_page_exact():
    # The real page carries the URL as `var playData = [{"file":"https:\/\/..."}]`.
    assert extract_stream_url(live_page("mtv1live")) == (
        "https://c201-node61-cdn.connectmedia.hu/110301/"
        "77501ff99c6e516054d35e0556e2aa35/6b16bebc/index.m3u8?v=5iip:203.0.113.7"
    )


@respx.mock
async def test_mediaklikk_resolve_live_page():
    respx.get("https://player.mediaklikk.hu/playernew/player.php?video=dunalive").mock(
        return_value=httpx.Response(200, text=live_page("dunalive"))
    )
    ch = Channel(
        id="duna", name="Duna", number=6, source="mediaklikk", options={"video": "dunalive"}
    )
    async with httpx.AsyncClient() as c:
        stream = await MediaklikkSource(c).resolve(ch)
    assert LIVE_URL.match(stream.url)
    assert "/110303/" in stream.url  # Duna's own stream, not another channel's
    assert stream.headers == {"Referer": REFERER}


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
