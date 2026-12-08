import gzip
from datetime import UTC, datetime, timedelta, timezone

from magyartv.epg import xmltv
from magyartv.models import Channel, Program
from magyartv.recordings.schedule import (
    active_slot,
    mask_to_weekdays,
    next_start,
    weekdays_to_mask,
)

from .conftest import FIXTURES

# ------------------------------------------------------------------ XMLTV


def test_parse_time_offsets():
    assert xmltv.parse_time("20261207060000 +0100") == datetime(2026, 12, 7, 5, 0, tzinfo=UTC)
    assert xmltv.parse_time("202612070600") == datetime(2026, 12, 7, 6, 0, tzinfo=UTC)


def test_parse_filters_and_prefers_hungarian():
    data = (FIXTURES / "guide.xml").read_bytes()
    progs = list(xmltv.parse(data, {"M1.hu": "m1"}))
    assert [p.title for p in progs] == ["Ma reggel", "Híradó"]
    assert progs[0].channel_id == "m1"
    assert progs[0].description == "Reggeli magazin"
    assert progs[0].category == "Hírek"


def test_parse_gzip():
    data = gzip.compress((FIXTURES / "guide.xml").read_bytes())
    assert len(list(xmltv.parse(data, {"M1.hu": "m1"}))) == 2


def test_render_roundtrip():
    start = datetime(2026, 12, 7, 5, tzinfo=UTC)
    p = Program("m1", start, start + timedelta(hours=1), "Híradó & co", "desc")
    out = xmltv.render([Channel(id="m1", name="M1", number=1, source="x")], [p])
    back = list(xmltv.parse(out, {"m1": "m1"}))
    assert back == [Program("m1", start, start + timedelta(hours=1), "Híradó & co", "desc")]
    # XMLTV spells it "programme"; Plex and others ignore anything else.
    assert b"<programme " in out and b"<program " not in out


def test_parse_accepts_nonstandard_program_tag():
    data = (FIXTURES / "guide.xml").read_bytes().replace(b"programme", b"program")
    assert len(list(xmltv.parse(data, {"M1.hu": "m1"}))) == 2


# ------------------------------------------------------------------ schedules

TZ = timezone(timedelta(hours=-5))


def test_weekday_mask():
    assert weekdays_to_mask(["mon", "Wednesday", "sun"]) == 1 | 4 | 64
    assert mask_to_weekdays(1 | 4 | 64) == ["mon", "wed", "sun"]


def test_one_off_slot():
    now = datetime(2026, 12, 7, 20, 30, tzinfo=TZ)
    slot = active_slot("2026-12-07T20:00:00", 3600, 0, now)
    assert slot and slot.remaining(now) == 1800
    assert active_slot("2026-12-07T21:00:00", 3600, 0, now) is None
    assert next_start("2026-12-07T21:00:00", 0, now) == datetime(2026, 12, 7, 21, tzinfo=TZ)


def test_repeating_slot_respects_weekdays():
    monday = datetime(2026, 12, 7, 19, 10, tzinfo=TZ)  # 2026-12-07 is a Monday
    assert active_slot("19:00", 1800, weekdays_to_mask(["mon"]), monday) is not None
    assert active_slot("19:00", 1800, weekdays_to_mask(["tue"]), monday) is None


def test_repeating_slot_across_midnight():
    tuesday_early = datetime(2026, 12, 8, 0, 30, tzinfo=TZ)
    slot = active_slot("23:30", 7200, weekdays_to_mask(["mon"]), tuesday_early)
    assert slot is not None and slot.start.day == 7


def test_next_start_repeating():
    monday_late = datetime(2026, 12, 7, 23, 0, tzinfo=TZ)
    nxt = next_start("19:00", weekdays_to_mask(["wed"]), monday_late)
    assert nxt == datetime(2026, 12, 9, 19, 0, tzinfo=TZ)
