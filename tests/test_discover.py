"""`magyartv discover`: finding stream URLs, testing them end to end, writing channels.yaml."""

import asyncio
from argparse import Namespace

import httpx
import pytest
import respx

from magyartv import __main__ as cli
from magyartv import config
from magyartv import discover as discover_mod
from magyartv.channels import ChannelConfigError, load_channels, parse_channels
from magyartv.discover import (
    append_entry,
    channel_with_url,
    discover,
    entry_yaml,
    find_stream_urls,
    looks_signed,
    make_entry,
    page_title,
    probe,
    slugify,
    sniff_media,
    suggest_name,
)

from .conftest import ROOT, fixture_text

TS = b"\x47" + b"\x00" * 187 + b"\x47" + b"\x00" * 187  # two MPEG-TS packets
MASTER = (
    "#EXTM3U\n"
    "#EXT-X-STREAM-INF:BANDWIDTH=800000,RESOLUTION=640x360\nlow/index.m3u8\n"
    "#EXT-X-STREAM-INF:BANDWIDTH=4500000,RESOLUTION=1920x1080\nhigh/index.m3u8\n"
)
MEDIA = "#EXTM3U\n#EXT-X-TARGETDURATION:6\n#EXTINF:6,\nseg1.ts\n#EXTINF:6,\nseg2.ts\n"
# Segments that play for only 0.2 s, so a deliberately slow server shows up in well under 1 s.
SHORT = "#EXTM3U\n#EXT-X-TARGETDURATION:1\n#EXTINF:0.2,\nseg1.ts\n#EXTINF:0.2,\nseg2.ts\n"


class SlowBody(httpx.AsyncByteStream):
    """A response body that arrives in pieces, with a pause before each."""

    def __init__(self, data: bytes, pieces: int, delay: float):
        step = -(-len(data) // pieces)
        self.chunks = [data[i : i + step] for i in range(0, len(data), step)]
        self.delay = delay

    async def __aiter__(self):
        for chunk in self.chunks:
            await asyncio.sleep(self.delay)
            yield chunk


def slow_segment(pieces=4, delay=0.15, **kw):
    return httpx.Response(200, stream=SlowBody(TS, pieces, delay), **kw)


CHANNELS = """\
# Channel registry (comment kept on purpose)
channels:
  - id: m1
    name: M1
    number: 1
    source: mediaklikk
    video: mtv1live

  - id: citytv
    name: City TV
    number: 8
    source: direct
    url: https://citytv.hu/playlist.m3u8  # inline comment
"""


# --- finding ---------------------------------------------------------------------------------


def test_find_stream_urls_real_citytv_page():
    # The URL sits HTML- and JSON-escaped inside a player's data-item attribute.
    page = fixture_text("citytv_home_202612.html")
    assert find_stream_urls(page, "https://citytv.hu/") == ["https://citytv.hu/playlist.m3u8"]
    assert page_title(page) == "City TV"


def test_find_stream_urls_shapes():
    page = """
      <video><source src="/live/a.m3u8"></video>
      <script>var cfg = {"file":"\\/\\/cdn.example.hu\\/b.m3u8?x=1"};</script>
      <script>var dup = '/live/a.m3u8';</script>
      <div data-x="{&quot;src&quot;:&quot;https://other.hu/c.m3u8&quot;}"></div>
      <a href="/notes.txt">x</a> <script>var ext = ".m3u8";</script>
    """
    assert find_stream_urls(page, "https://example.hu/tv/page.php") == [
        "https://example.hu/live/a.m3u8",
        "https://cdn.example.hu/b.m3u8?x=1",
        "https://other.hu/c.m3u8",
    ]


def test_sniff_media():
    assert sniff_media(TS) == "MPEG-TS"
    assert sniff_media(b"\x00\x00\x00\x18ftypiso6") == "fragmented MP4"
    assert sniff_media(b"ID3\x04\x00") == "AAC audio (no video)"
    assert sniff_media(b"<html>404</html>") is None


def test_looks_signed():
    assert looks_signed(
        "https://c1-node1-cdn.connectmedia.hu/110302/5d92dac5aaad7fc5b401559c1319d1fb/x/index.m3u8"
    )
    assert looks_signed("https://cdn.hu/live.m3u8?token=abc")
    assert not looks_signed("http://141.94.193.53:80/MAX4_HD/index.m3u8")
    assert not looks_signed("https://citytv.hu/playlist.m3u8")


# --- testing streams -------------------------------------------------------------------------


@respx.mock
async def test_probe_master_variant_segment():
    respx.get("https://s.hu/live/index.m3u8").mock(return_value=httpx.Response(200, text=MASTER))
    respx.get("https://s.hu/live/high/index.m3u8").mock(
        return_value=httpx.Response(200, text=MEDIA)
    )
    seg = respx.get("https://s.hu/live/high/seg2.ts").mock(
        return_value=httpx.Response(200, content=TS)
    )
    async with httpx.AsyncClient() as c:
        p = await probe(c, "https://s.hu/live/index.m3u8")
    assert p.ok, p.reason
    assert [v.resolution for v in p.variants] == ["1920x1080", "640x360"]  # best first
    assert p.live and p.segments == 2 and p.segment_format == "MPEG-TS"
    assert seg.called  # newest live segment was fetched
    assert p.headers == {}


@respx.mock
async def test_probe_finds_that_referer_is_needed():
    def guarded(request):
        if request.headers.get("referer") != "https://site.hu/tv":
            return httpx.Response(403)
        return httpx.Response(200, text=MEDIA if request.url.path.endswith(".m3u8") else None)

    respx.get("https://s.hu/a.m3u8").mock(side_effect=guarded)
    respx.get("https://s.hu/seg2.ts").mock(
        side_effect=lambda r: (
            httpx.Response(200, content=TS) if r.headers.get("referer") else httpx.Response(403)
        )
    )
    async with httpx.AsyncClient() as c:
        p = await probe(c, "https://s.hu/a.m3u8", referer="https://site.hu/tv")
    assert p.ok and p.headers == {"Referer": "https://site.hu/tv"}


@pytest.mark.parametrize(
    ("segment", "reason"),
    [
        (httpx.Response(404), "segment: HTTP 404"),
        (httpx.Response(200, text="<html>nope</html>"), "segment is not audio/video data"),
    ],
)
@respx.mock
async def test_probe_bad_segment(segment, reason):
    respx.get("https://s.hu/a.m3u8").mock(return_value=httpx.Response(200, text=MEDIA))
    respx.get("https://s.hu/seg2.ts").mock(return_value=segment)
    async with httpx.AsyncClient() as c:
        p = await probe(c, "https://s.hu/a.m3u8")
    assert not p.ok and p.reason == reason


@respx.mock
async def test_probe_measures_speed():
    respx.get("https://s.hu/a.m3u8").mock(return_value=httpx.Response(200, text=MEDIA))
    respx.get("https://s.hu/seg2.ts").mock(return_value=httpx.Response(200, content=TS))
    async with httpx.AsyncClient() as c:
        p = await probe(c, "https://s.hu/a.m3u8")
    assert p.ok and not p.slow and not p.tight
    assert p.segment_seconds == 6.0 and p.download_seconds < 6.0
    assert p.needed_mbps == pytest.approx(len(TS) * 8 / 6 / 1e6)


@respx.mock
async def test_probe_flags_slow_server():
    # A 0.2 s segment that takes ~0.6 s to arrive can't keep up.
    respx.get("https://s.hu/a.m3u8").mock(return_value=httpx.Response(200, text=SHORT))
    seg = respx.get("https://s.hu/seg2.ts").mock(return_value=slow_segment())
    async with httpx.AsyncClient() as c:
        p = await probe(c, "https://s.hu/a.m3u8", referer="https://site.hu/")
    assert not p.ok and p.slow
    assert p.reason.startswith("too slow to play smoothly: a 0.2s segment took")
    assert p.needed_mbps == pytest.approx(len(TS) * 8 / 0.2 / 1e6)
    assert seg.call_count == 1  # not retried with a Referer: that won't make it faster


@respx.mock
async def test_probe_stops_timing_a_very_slow_segment(monkeypatch):
    monkeypatch.setattr(discover_mod, "GRACE_SECONDS", 0.0)
    respx.get("https://s.hu/a.m3u8").mock(return_value=httpx.Response(200, text=SHORT))
    respx.get("https://s.hu/seg2.ts").mock(
        return_value=slow_segment(pieces=8, delay=0.15, headers={"Content-Length": str(len(TS))})
    )
    async with httpx.AsyncClient() as c:
        p = await probe(c, "https://s.hu/a.m3u8")
    assert p.slow and "took over" in p.reason
    assert p.download_seconds < 0.6  # gave up early instead of reading all 8 pieces
    assert p.needed_mbps == pytest.approx(len(TS) * 8 / 0.2 / 1e6)  # from Content-Length


@respx.mock
async def test_probe_falls_back_to_a_lower_quality_that_keeps_up():
    # 1080p is too slow, 360p arrives instantly: players would switch down, so it passes.
    respx.get("https://s.hu/live/index.m3u8").mock(return_value=httpx.Response(200, text=MASTER))
    respx.get("https://s.hu/live/high/index.m3u8").mock(
        return_value=httpx.Response(200, text=SHORT)
    )
    respx.get("https://s.hu/live/high/seg2.ts").mock(return_value=slow_segment())
    respx.get("https://s.hu/live/low/index.m3u8").mock(return_value=httpx.Response(200, text=MEDIA))
    respx.get("https://s.hu/live/low/seg2.ts").mock(return_value=httpx.Response(200, content=TS))
    async with httpx.AsyncClient() as c:
        p = await probe(c, "https://s.hu/live/index.m3u8")
    assert p.ok and not p.slow
    assert p.variant.resolution == "640x360" and p.best_too_slow.resolution == "1920x1080"


@respx.mock
async def test_probe_slow_when_every_quality_is_too_slow():
    respx.get("https://s.hu/live/index.m3u8").mock(return_value=httpx.Response(200, text=MASTER))
    for q in ("high", "low"):
        respx.get(f"https://s.hu/live/{q}/index.m3u8").mock(
            return_value=httpx.Response(200, text=SHORT)
        )
        respx.get(f"https://s.hu/live/{q}/seg2.ts").mock(side_effect=lambda r: slow_segment())
    async with httpx.AsyncClient() as c:
        p = await probe(c, "https://s.hu/live/index.m3u8")
    assert p.slow and not p.ok
    assert p.reason.endswith("lower qualities too slow as well")


@respx.mock
async def test_probe_marks_tight_streams(monkeypatch):
    monkeypatch.setattr(discover_mod, "HEADROOM", 0.0)  # any download time counts as tight
    respx.get("https://s.hu/a.m3u8").mock(return_value=httpx.Response(200, text=MEDIA))
    respx.get("https://s.hu/seg2.ts").mock(return_value=httpx.Response(200, content=TS))
    async with httpx.AsyncClient() as c:
        p = await probe(c, "https://s.hu/a.m3u8")
    assert p.ok and p.tight


@respx.mock
async def test_probe_not_a_playlist():
    respx.get("https://s.hu/a.m3u8").mock(return_value=httpx.Response(200, text="<html></html>"))
    async with httpx.AsyncClient() as c:
        p = await probe(c, "https://s.hu/a.m3u8")
    assert not p.ok and p.reason == "playlist: not an HLS playlist"


@respx.mock
async def test_discover_page_with_real_citytv_page():
    respx.get("https://citytv.hu/").mock(
        return_value=httpx.Response(200, text=fixture_text("citytv_home_202612.html"))
    )
    respx.get("https://citytv.hu/playlist.m3u8").mock(
        return_value=httpx.Response(200, text=MEDIA.replace("seg", "https://citytv.hu/Segment"))
    )
    respx.get("https://citytv.hu/Segment2.ts").mock(return_value=httpx.Response(200, content=TS))
    async with httpx.AsyncClient() as c:
        d = await discover(c, "https://citytv.hu/")
    assert d.kind == "page" and d.title == "City TV" and d.found == 1
    assert d.best() and d.best().url == "https://citytv.hu/playlist.m3u8"


@respx.mock
async def test_discover_playlist_url_directly():
    url = "http://203.0.113.5:80/MAX4_HD/index.m3u8"
    respx.get(url).mock(return_value=httpx.Response(200, text=MEDIA))
    respx.get("http://203.0.113.5:80/MAX4_HD/seg2.ts").mock(
        return_value=httpx.Response(200, content=TS)
    )
    async with httpx.AsyncClient() as c:
        d = await discover(c, url)
    assert d.kind == "playlist" and d.best() and d.best().url == url
    assert suggest_name(d, url) == "MAX4 HD"


@respx.mock
async def test_discover_page_without_streams():
    respx.get("https://site.hu/").mock(return_value=httpx.Response(200, text="<p>hi</p>"))
    async with httpx.AsyncClient() as c:
        d = await discover(c, "https://site.hu/")
    assert d.best() is None and "no .m3u8 URLs" in d.error


# --- channels.yaml ---------------------------------------------------------------------------


def test_slugify_and_names():
    assert slugify("City TV") == "citytv"
    assert slugify("Duna Wörld!") == "dunaworld"


def test_make_entry_picks_unique_id_and_next_number():
    channels = parse_channels(CHANNELS)
    e = make_entry(channels, "City TV", "https://x.hu/a.m3u8", {"Referer": "https://x.hu/"})
    assert e == {
        "id": "citytv2",
        "name": "City TV",
        "number": 9,
        "source": "direct",
        "url": "https://x.hu/a.m3u8",
        "headers": {"Referer": "https://x.hu/"},
    }
    with pytest.raises(ChannelConfigError, match="already exists"):
        make_entry(channels, "X", "https://x.hu/a.m3u8", channel_id="m1")


def test_make_entry_with_logo():
    e = make_entry([], "X", "https://x.hu/a.m3u8", logo="https://x.hu/logo.png")
    assert e["logo"] == "https://x.hu/logo.png"
    assert parse_channels("channels:\n" + entry_yaml(e))[0].logo == "https://x.hu/logo.png"


def test_entry_yaml_quotes_yaml_keywords():
    # A bare `on` would load as True, so the dump must quote it.
    text = entry_yaml({"id": "on", "name": "On", "number": 3, "source": "direct", "url": "u"})
    assert text.startswith("  - id: 'on'\n    name: 'On'\n")


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_append_entry_keeps_comments_and_line_endings(tmp_path, newline):
    path = tmp_path / "channels.yaml"
    path.write_bytes(CHANNELS.replace("\n", newline).encode())
    entry = make_entry(load_channels(path), "MAX4 HD", "http://203.0.113.5/MAX4_HD/index.m3u8")
    append_entry(path, entry)
    raw = path.read_bytes().decode()
    assert raw.startswith("# Channel registry (comment kept on purpose)" + newline)
    assert "# inline comment" in raw
    assert "\n" not in raw.replace("\r\n", "") if newline == "\r\n" else "\r" not in raw
    assert [c.id for c in load_channels(path)] == ["m1", "citytv", "max4hd"]


def test_append_entry_refuses_when_channels_is_not_last(tmp_path):
    path = tmp_path / "channels.yaml"
    path.write_text(CHANNELS + "other:\n  key: 1\n", encoding="utf-8")
    before = path.read_text(encoding="utf-8")
    with pytest.raises(ChannelConfigError):
        append_entry(path, make_entry(load_channels(path), "New", "https://n.hu/a.m3u8"))
    assert path.read_text(encoding="utf-8") == before


def test_channel_with_url_matches_stream_and_player_pages():
    channels = parse_channels(CHANNELS)
    assert channel_with_url(channels, "https://citytv.hu/playlist.m3u8").id == "citytv"
    page = "https://player.mediaklikk.hu/playernew/player.php?video=mtv1live"
    assert channel_with_url(channels, page).id == "m1"
    assert channel_with_url(channels, "https://new.hu/a.m3u8") is None


def test_real_channels_yaml_is_appendable(tmp_path):
    # Guards the layout --add relies on: `channels:` must stay the last section.
    path = tmp_path / "channels.yaml"
    path.write_bytes((ROOT / "channels.yaml").read_bytes())
    append_entry(path, make_entry(load_channels(path), "Test", "https://t.hu/a.m3u8"))
    assert load_channels(path)[-1].id == "test"


# --- CLI -------------------------------------------------------------------------------------


def _args(url, **kw):
    opts = {
        "name": None,
        "channel_id": None,
        "number": None,
        "logo": None,
        "group": None,
        "add": False,
    }
    return Namespace(url=url, allow_slow=False, **{**opts, **kw})


@pytest.fixture
def cli_settings(settings, tmp_path, monkeypatch):
    settings.channels_file = tmp_path / "channels.yaml"
    settings.channels_file.write_text(CHANNELS, encoding="utf-8")
    monkeypatch.setattr(config, "get_settings", lambda: settings)
    return settings


def _mock_max4():
    url = "http://203.0.113.5:80/MAX4_HD/index.m3u8"
    respx.get(url).mock(return_value=httpx.Response(200, text=MEDIA))
    respx.get("http://203.0.113.5:80/MAX4_HD/seg2.ts").mock(
        return_value=httpx.Response(200, content=TS)
    )
    return url


@respx.mock
async def test_cli_prints_entry_without_writing(cli_settings, capsys):
    url = _mock_max4()
    assert await cli._discover(_args(url)) == 0
    out = capsys.readouterr().out
    assert "OK   " + url in out and "  - id: max4hd\n    name: MAX4 HD\n    number: 9" in out
    assert cli_settings.channels_file.read_text(encoding="utf-8") == CHANNELS


@respx.mock
async def test_cli_add_appends_entry(cli_settings, capsys):
    url = _mock_max4()
    args = _args(url)
    args.add, args.name = True, "MAX4"
    assert await cli._discover(args) == 0
    added = load_channels(cli_settings.channels_file)[-1]
    assert (added.id, added.name, added.number, added.options["url"]) == ("max4", "MAX4", 9, url)
    assert "Restart the server" in capsys.readouterr().out


def _mock_slow(url="http://203.0.113.5/MAX4_HD/index.m3u8"):
    respx.get(url).mock(return_value=httpx.Response(200, text=SHORT))
    respx.get("http://203.0.113.5/MAX4_HD/seg2.ts").mock(side_effect=lambda r: slow_segment())
    return url


@respx.mock
async def test_cli_refuses_slow_stream(cli_settings, capsys):
    args = _args(_mock_slow())
    args.add = True
    assert await cli._discover(args) == 1
    out = capsys.readouterr().out
    assert "SLOW " in out and "too slow to play smoothly" in out and "--allow-slow" in out
    assert cli_settings.channels_file.read_text(encoding="utf-8") == CHANNELS


@respx.mock
async def test_cli_allow_slow_adds_anyway(cli_settings):
    args = _args(_mock_slow())
    args.add, args.allow_slow = True, True
    assert await cli._discover(args) == 0
    assert load_channels(cli_settings.channels_file)[-1].id == "max4hd"


@respx.mock
async def test_cli_add_refuses_signed_page_stream(cli_settings, capsys):
    signed = "https://cdn.hu/110302/5d92dac5aaad7fc5b401559c1319d1fb/x/index.m3u8"
    respx.get("https://tv.hu/").mock(
        return_value=httpx.Response(200, text=f'<title>TV</title><script>f="{signed}"</script>')
    )
    respx.get(signed).mock(return_value=httpx.Response(200, text=MEDIA))
    respx.get("https://cdn.hu/110302/5d92dac5aaad7fc5b401559c1319d1fb/x/seg2.ts").mock(
        return_value=httpx.Response(200, content=TS)
    )
    args = _args("https://tv.hu/")
    args.add = True
    assert await cli._discover(args) == 1
    assert "will probably expire" in capsys.readouterr().out
    assert cli_settings.channels_file.read_text(encoding="utf-8") == CHANNELS


@respx.mock
async def test_cli_reports_existing_channel(cli_settings, capsys):
    page = "https://player.mediaklikk.hu/playernew/player.php?video=mtv1live"
    stream = "https://cdn.hu/a.m3u8"
    respx.get(page).mock(return_value=httpx.Response(200, text=f'<script>f="{stream}"</script>'))
    respx.get(stream).mock(return_value=httpx.Response(200, text=MEDIA))
    respx.get("https://cdn.hu/seg2.ts").mock(return_value=httpx.Response(200, content=TS))
    assert await cli._discover(_args(page)) == 0
    assert "Already in" in capsys.readouterr().out
