"""mediaklikk guide scraper.

The fixture is a real response captured from mediaklikk.hu (Duna, 2022-10-28), taken from
iptv-org/epg (public domain). The expected values match that project's own test.
"""

from datetime import UTC, date, datetime, timedelta
from urllib.parse import parse_qs

import httpx
import pytest
import respx

from magyartv.channels import ChannelConfigError, ChannelRegistry, load_channels
from magyartv.db import Database
from magyartv.epg import EPG
from magyartv.epg.mediaklikk import GUIDE_URL, fetch_channel, parse_guide
from magyartv.models import Channel, Program

from .conftest import ROOT, fixture_text

FIXTURE = "mediaklikk_guide_duna_20221028.html"


def item(start: str, till: str, title: str, desc: str = "") -> str:
    return (
        f'<li class="program_body" data-from="{start}" data-till="{till}">'
        f'<div class="time"><time>x</time></div>'
        f'<div class="program_info"><h1> {title} </h1><p>1. rész</p></div>'
        f'<div class="program_about"><div class="program_description"><p>{desc}</p></div></div>'
        f"</li>"
    )


def test_parse_real_capture():
    progs = parse_guide(fixture_text(FIXTURE), "duna")
    assert len(progs) == 57
    first, last = progs[0], progs[-1]
    assert first.channel_id == "duna"
    assert first.start == datetime(2022, 10, 27, 22, 0, 46, tzinfo=UTC)
    assert first.stop == datetime(2022, 10, 27, 22, 54, 0, tzinfo=UTC)
    assert first.title == "A hegyi doktor - I. évad"
    assert first.description.startswith("13. rész, 47 perc\nMaxl iskolatársának")
    assert first.description.endswith("elszöktetni.\n(Eredeti hang digitálisan.)")
    # last item has data-till="+0200" (unknown): falls back to 30 minutes
    assert last.title == "Szemtől szemben (1967)"
    assert last.start == datetime(2022, 10, 28, 20, 35, 5, tzinfo=UTC)
    assert last.stop == last.start + timedelta(minutes=30)
    assert "Brad Fletcher bostoni történelemtanár" in last.description


def test_real_capture_is_contiguous():
    progs = parse_guide(fixture_text(FIXTURE), "duna")
    assert all(a.stop == b.start for a, b in zip(progs, progs[1:], strict=False))
    assert all(p.title and p.stop > p.start for p in progs)


def test_empty_and_garbage():
    assert parse_guide("<!DOCTYPE html><html><body></body></html>", "x") == []
    assert parse_guide('<li class="program_body" data-from="bad"><h1>x</h1></li>', "x") == []


def test_unclosed_tags_do_not_merge_items():
    html = (
        '<li class="program_body" data-from="2026-12-07 06:00:00+0100" data-till="+0100">'
        '<div class="program_info"><h1>Első</h1><span>unclosed'
        '<li class="program_body" data-from="2026-12-07 07:00:00+0100" data-till="+0100">'
        '<div class="program_info"><h1>Második</h1></div></li>'
    )
    progs = parse_guide(html, "m1")
    assert [p.title for p in progs] == ["Első", "Második"]
    assert progs[0].stop == progs[1].start  # unknown end filled from next start


@respx.mock
async def test_fetch_channel_posts_form_and_joins_days():
    def reply(request: httpx.Request) -> httpx.Response:
        form = parse_qs(request.content.decode())
        assert form["ChannelIds"] == ["1,"]
        assert request.headers["referer"] == "https://mediaklikk.hu/"
        day = form["Date"][0]
        if day == "2026-12-07":
            body = item("2026-12-07 23:00:00+0100", "+0100", "Késői film")
        else:
            body = item("2026-12-08 00:30:00+0100", "2026-12-08 01:00:00+0100", "Híradó")
        return httpx.Response(200, text=body)

    route = respx.post(GUIDE_URL).mock(side_effect=reply)
    async with httpx.AsyncClient() as c:
        progs = await fetch_channel(c, "m1", "1", [date(2026, 12, 7), date(2026, 12, 8)])
    assert route.call_count == 2
    assert [p.title for p in progs] == ["Késői film", "Híradó"]
    # the late film's unknown end comes from the next day's first program
    assert progs[0].stop == progs[1].start


@respx.mock
async def test_refresh_native_stores_and_reports(tmp_path):
    respx.post(GUIDE_URL).mock(return_value=httpx.Response(200, text=fixture_text(FIXTURE)))
    reg = ChannelRegistry(
        [
            Channel(
                id="duna",
                name="Duna",
                number=6,
                source="mediaklikk",
                guide_source="mediaklikk",
                guide_id="3",
            ),
            Channel(id="citytv", name="City", number=8, source="direct"),
        ]
    )
    db = Database(tmp_path / "db.sqlite3")
    async with httpx.AsyncClient() as c:
        epg = EPG(db, reg, c)
        errors: list[str] = []
        n = await epg.refresh_native(keep_days=2, errors=errors)
    assert n == 57 and errors == []
    assert epg.channel_status["duna"] == {"source": "mediaklikk", "programs": 57, "error": None}
    assert "citytv" not in epg.channel_status
    db.close()


@respx.mock
async def test_refresh_native_records_errors(tmp_path):
    respx.post(GUIDE_URL).mock(return_value=httpx.Response(503))
    reg = ChannelRegistry(
        [
            Channel(
                id="m1",
                name="M1",
                number=1,
                source="mediaklikk",
                guide_source="mediaklikk",
                guide_id="1",
            )
        ]
    )
    db = Database(tmp_path / "db.sqlite3")
    async with httpx.AsyncClient() as c:
        epg = EPG(db, reg, c)
        await epg.refresh([], keep_days=1)
    assert "m1" in epg.last_error and epg.channel_status["m1"]["error"]
    db.close()


def test_replace_channel_supersedes_from_first_start(tmp_path):
    db = Database(tmp_path / "db.sqlite3")
    epg = EPG(db, ChannelRegistry([]), None)
    t0 = datetime(2026, 12, 7, 18, tzinfo=UTC)
    h = timedelta(hours=1)
    epg.replace_channel(
        "m1", [Program("m1", t0, t0 + h, "Régi A"), Program("m1", t0 + h, t0 + 2 * h, "Régi B")]
    )
    # new scrape starts at t0+h with a changed schedule: Régi A stays, Régi B is replaced
    epg.replace_channel("m1", [Program("m1", t0 + h + timedelta(minutes=5), t0 + 2 * h, "Új")])
    titles = [r["title"] for r in db.query("SELECT title FROM programs ORDER BY start")]
    assert titles == ["Régi A", "Új"]
    db.close()


def test_channels_yaml_has_mediaklikk_guides():
    chans = {c.id: c for c in load_channels(ROOT / "channels.yaml")}
    expected = {"m1": "1", "m2": "2", "m4": "30", "m5": "33", "duna": "3", "dunaworld": "4"}
    for cid, gid in expected.items():
        assert (chans[cid].guide_source, chans[cid].guide_id) == ("mediaklikk", gid)
    assert chans["citytv"].guide_source is None


def test_guide_config_validation(tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text("channels:\n  - {id: a, name: A, source: direct, url: x, guide: {id: 1}}\n")
    with pytest.raises(ChannelConfigError, match="guide"):
        load_channels(p)


def test_healthz_includes_guide_status(client):
    assert "guide" in client.get("/healthz").json()
