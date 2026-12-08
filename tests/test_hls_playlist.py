from urllib.parse import parse_qs, urlparse

from magyartv.hls import (
    best_variant,
    decode_url,
    encode_url,
    is_master,
    parse_variants,
    pick_variant,
    rewrite_playlist,
    segment_path,
    single_variant,
)
from magyartv.models import Channel
from magyartv.playlist import render_m3u

from .conftest import fixture_text

BASE = "https://cdn.example.com/live/master.m3u8"


def test_variants_and_best():
    text = fixture_text("master.m3u8")
    assert is_master(text)
    vs = parse_variants(text, BASE)
    assert [v.bandwidth for v in vs] == [800000, 2500000]
    best = best_variant(vs)
    assert best.url == "https://cdn.example.com/live/02.m3u8"
    assert best.resolution == "1280x720"


def test_sign_roundtrip_and_tamper():
    q = encode_url("k", "m1", "https://a/b.ts")
    assert decode_url("k", "m1", q["u"], q["s"]) == "https://a/b.ts"
    assert decode_url("k", "m2", q["u"], q["s"]) is None  # bound to channel
    assert decode_url("other", "m1", q["u"], q["s"]) is None
    assert decode_url("k", "m1", "!!", q["s"]) is None


def test_rewrite_media_playlist():
    out = rewrite_playlist(
        fixture_text("media.m3u8"),
        "https://cdn.example.com/live/02.m3u8",
        key="k",
        channel_id="m1",
        proxy_base="/stream/m1",
        extra={"token": "t"},
    )
    lines = out.splitlines()
    segs = [line for line in lines if line.startswith("/stream/m1/segment.ts?")]
    assert len(segs) == 2
    urls = []
    for s in segs:
        q = parse_qs(urlparse(s).query)
        assert q["token"] == ["t"]
        urls.append(decode_url("k", "m1", q["u"][0], q["s"][0]))
    assert urls == [
        "https://cdn.example.com/live/seg100.ts",
        "https://cdn2.example.com/abs/seg101.ts",
    ]
    key_line = next(line for line in lines if line.startswith("#EXT-X-KEY"))
    assert 'URI="/stream/m1/segment?' in key_line  # no extension upstream, none here
    assert "#EXT-X-MEDIA-SEQUENCE:100" in lines


def test_rewrite_master_points_at_playlist_route():
    out = rewrite_playlist(
        fixture_text("master.m3u8"),
        BASE,
        key="k",
        channel_id="m1",
        proxy_base="/stream/m1",
        extra={},
    )
    assert out.count("/stream/m1/playlist?") == 2
    assert "segment" not in out


def test_segment_path_keeps_media_extension():
    # ffmpeg 7.1+ rejects HLS segments whose URL has no media extension (Jellyfin, Plex...).
    assert segment_path("https://a.hu/x/seg-1.ts?token=1") == "segment.ts"
    assert segment_path("https://a.hu/x/seg.M4S") == "segment.m4s"
    assert segment_path("https://a.hu/k?id=1") == "segment"
    assert segment_path("https://a.hu/x.y/key") == "segment"
    assert segment_path("https://a.hu/x/sub-1.webvtt") == "segment.webvtt"
    assert segment_path("https://a.hu/x/seg.toolongext") == "segment"


def test_render_m3u():
    chans = [
        Channel(id="m1", name="M1", number=1, source="x", logo="m1.png"),
        Channel(id="c", name='Q"uote', number=8, source="x"),
    ]
    out = render_m3u(
        chans,
        stream_url=lambda c: f"http://h/stream/{c.id}/index.m3u8",
        logo_url=lambda c: f"http://h/{c.logo}" if c.logo else None,
        epg_url="http://h/epg.xml",
    )
    lines = out.splitlines()
    assert lines[0] == '#EXTM3U url-tvg="http://h/epg.xml" x-tvg-url="http://h/epg.xml"'
    assert 'tvg-id="m1"' in lines[1] and 'tvg-chno="1"' in lines[1]
    assert 'tvg-logo="http://h/m1.png"' in lines[1]
    assert lines[1].endswith(",M1")
    assert lines[2] == "http://h/stream/m1/index.m3u8"
    assert "tvg-logo" not in lines[3] and "Q'uote" in lines[3]


MTVA = "https://cdn.example.com/m1/index.m3u8"


def test_pick_variant_with_separate_audio():
    pick = pick_variant(fixture_text("master_audio.m3u8"), MTVA)
    assert pick.url == "https://cdn.example.com/m1/M1-avc1_3699968=10005.m3u8"
    # The variant is silent on its own; its sound is the AUDIO group's rendition.
    assert pick.audio_url == "https://cdn.example.com/m1/M1-mp4a_140800_hun=20000.m3u8"
    assert pick_variant(fixture_text("master_audio.m3u8"), MTVA, 720).url.endswith("10004.m3u8")
    assert pick_variant(fixture_text("master_audio.m3u8"), MTVA, 100).url.endswith("10000.m3u8")
    assert pick_variant(fixture_text("media.m3u8"), MTVA) is None


def test_pick_variant_without_audio_group():
    pick = pick_variant(fixture_text("master.m3u8"), BASE)
    assert pick.url == "https://cdn.example.com/live/02.m3u8"
    assert pick.audio_url is None


def test_single_variant_keeps_one_quality_and_its_audio():
    out = single_variant(fixture_text("master_audio.m3u8"), MTVA, 720)
    lines = out.splitlines()
    assert lines[0] == "#EXTM3U"
    assert "#EXT-X-VERSION:5" in lines
    assert sum(ln.startswith("#EXT-X-STREAM-INF") for ln in lines) == 1
    assert "RESOLUTION=1280x720" in out and "1920x1080" not in out
    assert 'URI="https://cdn.example.com/m1/M1-mp4a_140800_hun=20000.m3u8"' in out
    assert "SUBTITLES" not in out  # no subtitle playlist for ffmpeg to fetch
    assert lines[-1] == "https://cdn.example.com/m1/M1-avc1_1999968=10004.m3u8"
    assert single_variant(fixture_text("media.m3u8"), MTVA) is None
