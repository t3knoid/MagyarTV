"""Read-ahead segment cache (segcache.py) and its use by the /stream proxy."""

import asyncio

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from magyartv import segcache
from magyartv.main import create_app
from magyartv.segcache import SegmentCache, TooLarge, UpstreamError

from .conftest import fixture_text

BASE = "https://cdn.hu/live/"


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def playlist(first: int, count: int, target: int = 2, end: bool = False) -> str:
    lines = ["#EXTM3U", f"#EXT-X-TARGETDURATION:{target}", f"#EXT-X-MEDIA-SEQUENCE:{first}"]
    for n in range(first, first + count):
        lines += [f"#EXTINF:{target}.0,", f"seg{n}.ts"]
    if end:
        lines.append("#EXT-X-ENDLIST")
    return "\n".join(lines) + "\n"


def mock_segments(first: int, count: int):
    return {
        n: respx.get(f"{BASE}seg{n}.ts").mock(
            return_value=httpx.Response(200, content=b"\x47" * 188 * n)
        )
        for n in range(first, first + count)
    }


async def settle(cache: SegmentCache):
    """Let read-ahead downloads that are already scheduled finish."""
    for _ in range(50):
        tasks = [t for w in cache._watchers.values() for t in w.tasks]
        if not tasks and not cache._inflight:
            return
        await asyncio.sleep(0.01)


# --- cache -----------------------------------------------------------------------------------


@respx.mock
async def test_second_request_is_served_from_memory():
    seg = respx.get(f"{BASE}a.ts").mock(
        return_value=httpx.Response(200, content=b"TS", headers={"content-type": "video/mp2t"})
    )
    async with httpx.AsyncClient() as c:
        cache = SegmentCache(c, 10_000)
        first = await cache.fetch(f"{BASE}a.ts", {"Referer": "r"})
        second = await cache.fetch(f"{BASE}a.ts", {"Referer": "r"})
    assert first.data == second.data == b"TS" and second.content_type == "video/mp2t"
    assert seg.call_count == 1 and cache.hits == 1
    assert seg.calls.last.request.headers["referer"] == "r"


@respx.mock
async def test_concurrent_requests_share_one_download():
    async def slow(request):
        await asyncio.sleep(0.05)
        return httpx.Response(200, content=b"TS")

    seg = respx.get(f"{BASE}a.ts").mock(side_effect=slow)
    async with httpx.AsyncClient() as c:
        cache = SegmentCache(c, 10_000)
        results = await asyncio.gather(*(cache.fetch(f"{BASE}a.ts", {}) for _ in range(3)))
    assert [r.data for r in results] == [b"TS"] * 3
    assert seg.call_count == 1 and cache.joined == 2


@respx.mock
async def test_disconnecting_player_does_not_cancel_shared_download():
    async def slow(request):
        await asyncio.sleep(0.05)
        return httpx.Response(200, content=b"TS")

    seg = respx.get(f"{BASE}a.ts").mock(side_effect=slow)
    async with httpx.AsyncClient() as c:
        cache = SegmentCache(c, 10_000)
        leaver = asyncio.create_task(cache.fetch(f"{BASE}a.ts", {}))
        await asyncio.sleep(0.01)
        leaver.cancel()
        stayer = await cache.fetch(f"{BASE}a.ts", {})
    assert stayer.data == b"TS" and seg.call_count == 1


@respx.mock
async def test_entries_expire():
    clock = Clock()
    seg = respx.get(f"{BASE}a.ts").mock(return_value=httpx.Response(200, content=b"TS"))
    async with httpx.AsyncClient() as c:
        cache = SegmentCache(c, 10_000, now=clock)
        await cache.fetch(f"{BASE}a.ts", {}, ttl=60)
        clock.t += 59
        await cache.fetch(f"{BASE}a.ts", {})
        clock.t += 2
        await cache.fetch(f"{BASE}a.ts", {})
    assert seg.call_count == 2


@respx.mock
async def test_size_cap_evicts_least_recently_used():
    for name in "abc":
        respx.get(f"{BASE}{name}.ts").mock(return_value=httpx.Response(200, content=b"x" * 400))
    async with httpx.AsyncClient() as c:
        cache = SegmentCache(c, 1000)
        await cache.fetch(f"{BASE}a.ts", {})
        await cache.fetch(f"{BASE}b.ts", {})
        await cache.fetch(f"{BASE}a.ts", {})  # a is now more recent than b
        await cache.fetch(f"{BASE}c.ts", {})
    assert list(cache._entries) == [f"{BASE}a.ts", f"{BASE}c.ts"]
    assert cache.stats()["mb"] == 0.0 and cache._bytes == 800


@respx.mock
async def test_errors_and_oversized_responses_are_not_cached(monkeypatch):
    monkeypatch.setattr(segcache, "MAX_ENTRY_BYTES", 100)
    respx.get(f"{BASE}gone.ts").mock(return_value=httpx.Response(404))
    respx.get(f"{BASE}big.ts").mock(return_value=httpx.Response(200, content=b"x" * 101))
    async with httpx.AsyncClient() as c:
        cache = SegmentCache(c, 10_000)
        with pytest.raises(UpstreamError) as e:
            await cache.fetch(f"{BASE}gone.ts", {})
        assert e.value.status == 404
        with pytest.raises(TooLarge):
            await cache.fetch(f"{BASE}big.ts", {})
    assert not cache._entries


# --- read-ahead ------------------------------------------------------------------------------


@respx.mock
async def test_watch_reads_ahead_only_the_newest_segments():
    segs = mock_segments(1, 10)
    async with httpx.AsyncClient() as c:
        cache = SegmentCache(c, 10_000_000, poll_interval=60)
        cache.watch("m1", f"{BASE}index.m3u8", {}, playlist(1, 10), f"{BASE}index.m3u8")
        await settle(cache)
        assert [n for n, r in segs.items() if r.called] == [7, 8, 9, 10]
        hit = await cache.fetch(f"{BASE}seg9.ts", {})  # what the player asks for next
        assert hit.data == b"\x47" * 188 * 9 and segs[9].call_count == 1
        assert cache.stats()["watching"] == ["m1"] and cache.prefetched == 4
        await cache.close()


@respx.mock
async def test_watcher_follows_playlist_and_stops_when_idle():
    clock = Clock()
    segs = mock_segments(1, 5)
    polls = respx.get(f"{BASE}index.m3u8").mock(
        side_effect=[httpx.Response(200, text=playlist(2, 4))]
        + [httpx.Response(200, text=playlist(3, 3))] * 10
    )
    async with httpx.AsyncClient() as c:
        cache = SegmentCache(c, 10_000_000, poll_interval=0.02, now=clock)
        cache.watch("m1", f"{BASE}index.m3u8", {}, playlist(1, 4), f"{BASE}index.m3u8")
        for _ in range(100):  # the first poll finds seg5, which appeared after the player
            if segs[5].called:
                break
            await asyncio.sleep(0.01)
        assert segs[5].called and polls.called
        clock.t += 1000  # no player has asked for the playlist since
        await asyncio.sleep(0.1)
        assert cache.stats()["watching"] == []
        await cache.close()


@respx.mock
async def test_on_demand_playlists_are_not_read_ahead():
    segs = mock_segments(1, 3)
    async with httpx.AsyncClient() as c:
        cache = SegmentCache(c, 10_000_000)
        cache.watch("vod", f"{BASE}index.m3u8", {}, playlist(1, 3, end=True), f"{BASE}x")
        await asyncio.sleep(0.02)
    assert not any(r.called for r in segs.values()) and not cache._watchers


async def test_disabled_cache_does_nothing():
    async with httpx.AsyncClient() as c:
        cache = SegmentCache(c, 0)
        cache.watch("m1", f"{BASE}index.m3u8", {}, playlist(1, 3), f"{BASE}index.m3u8")
        assert not cache.enabled and not cache._watchers


# --- through the proxy -----------------------------------------------------------------------

PLAYER = "https://player.mediaklikk.hu/playernew/player.php?video=mtv1live"
UPSTREAM = "https://c202-node62-cdn.connectmedia.hu/1100/a6f95540a87425cf2049d1c8bed6cf76/5a8b8932/"


def _segment_url(client) -> str:
    master = client.get("/stream/m1/index.m3u8")
    variant = [ln for ln in master.text.splitlines() if ln.startswith("/stream/")][1]
    media = client.get(variant)
    return next(ln for ln in media.text.splitlines() if ln.startswith("/stream/m1/segment"))


def _mock_upstream(respx_mock):
    respx_mock.get(PLAYER).mock(
        return_value=httpx.Response(200, text=fixture_text("mediaklikk_player_jw.html"))
    )
    respx_mock.get(UPSTREAM + "index.m3u8?v=5i").mock(
        return_value=httpx.Response(200, text=fixture_text("master.m3u8"))
    )
    respx_mock.get(UPSTREAM + "02.m3u8").mock(
        return_value=httpx.Response(200, text=fixture_text("media.m3u8"))
    )
    respx_mock.get("https://cdn2.example.com/abs/seg101.ts").mock(
        return_value=httpx.Response(200, content=b"x")
    )
    return respx_mock.get(UPSTREAM + "seg100.ts").mock(
        return_value=httpx.Response(
            200, content=b"TS" * 100, headers={"content-type": "video/mp2t"}
        )
    )


def test_proxy_serves_repeat_segment_requests_from_memory(client, respx_mock):
    seg = _mock_upstream(respx_mock)
    url = _segment_url(client)
    for _ in range(3):  # e.g. three devices on the same channel
        r = client.get(url)
        assert r.status_code == 200 and r.content == b"TS" * 100
        assert r.headers["content-type"] == "video/mp2t"
    assert seg.call_count == 1
    stats = client.get("/healthz").json()["segment_cache"]
    assert stats["enabled"] and stats["watching"] == ["m1"]


def test_proxy_range_requests_and_disabled_cache_pass_through(settings, respx_mock):
    seg = _mock_upstream(respx_mock)
    settings.segment_cache_mb = 0
    with TestClient(create_app(settings, background=False)) as c:
        url = _segment_url(c)
        assert c.get(url).content == b"TS" * 100
        assert c.get(url).content == b"TS" * 100
        assert c.get("/healthz").json()["segment_cache"]["enabled"] is False
    assert seg.call_count == 2

    seg.reset()
    settings.segment_cache_mb = 256
    with TestClient(create_app(settings, background=False)) as c:
        url = _segment_url(c)
        c.get(url, headers={"Range": "bytes=0-9"})
        c.get(url, headers={"Range": "bytes=0-9"})
    ranged = [call for call in seg.calls if call.request.headers.get("range") == "bytes=0-9"]
    assert len(ranged) == 2
