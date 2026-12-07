"""Recorder tests use a fake ffmpeg script, so no network or real ffmpeg is needed."""

import asyncio
import stat
from datetime import datetime, timedelta
from pathlib import Path

import httpx
import pytest

from magyartv.channels import ChannelRegistry
from magyartv.db import Database
from magyartv.models import Channel, ResolvedStream
from magyartv.recordings import Recorder
from magyartv.resolver import Resolver

FAKE_FFMPEG = """#!/bin/sh
# last argument is the output path
for last; do :; done
printf 'fake-ts-data' > "$last"
[ -n "$FAIL" ] && { echo "boom" >&2; exit 1; }
sleep "${SLEEP:-0}"
"""


class FakeResolver(Resolver):
    async def resolve(self, channel_id, *, force=False):
        self.channel(channel_id)
        return ResolvedStream(url="https://example.invalid/live.m3u8", headers={"Referer": "r"})


@pytest.fixture
def recorder(tmp_path, settings, monkeypatch):
    ff = tmp_path / "ffmpeg"
    ff.write_text(FAKE_FFMPEG)
    ff.chmod(ff.stat().st_mode | stat.S_IEXEC)
    settings.ffmpeg_path = str(ff)
    db = Database(tmp_path / "db.sqlite3")
    reg = ChannelRegistry([Channel(id="m1", name="M1", number=1, source="direct")])
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(404)))
    rec = Recorder(db, FakeResolver(reg, client, 60), settings)
    yield rec
    db.close()


async def _wait_done(rec, rec_id, seconds=5.0):
    for _ in range(int(seconds / 0.05)):
        row = rec.db.query("SELECT * FROM recordings WHERE id = ?", (rec_id,))[0]
        if row["status"] != "recording":
            return row
        await asyncio.sleep(0.05)
    raise AssertionError("recording did not finish")


async def test_record_now_success(recorder):
    rec_id = await recorder.start("m1", 5, "Híradó / este")
    row = await _wait_done(recorder, rec_id)
    assert row["status"] == "done"
    assert row["path"].endswith("_M1_Híradó_este.ts")
    assert Path(row["path"]).read_bytes() == b"fake-ts-data"


async def test_ffmpeg_failure_keeps_partial_file(recorder, monkeypatch):
    monkeypatch.setenv("FAIL", "1")
    row = await _wait_done(recorder, await recorder.start("m1", 5))
    assert row["status"] == "done" and "boom" in row["error"]


async def test_cancel(recorder, monkeypatch):
    monkeypatch.setenv("SLEEP", "30")
    rec_id = await recorder.start("m1", 60)
    await asyncio.sleep(0.3)
    assert await recorder.cancel(rec_id)
    row = await _wait_done(recorder, rec_id)
    assert row["status"] == "cancelled"


async def test_tick_starts_once_and_disables_one_off(recorder):
    now = datetime.now().astimezone()
    recorder.db.execute(
        "INSERT INTO schedules (channel_id, title, start_time, duration_s, weekdays) "
        "VALUES ('m1', 'x', ?, 600, 0)",
        ((now - timedelta(minutes=1)).replace(tzinfo=None).isoformat(),),
    )
    started = await recorder.tick(now)
    assert len(started) == 1
    assert await recorder.tick(now) == []  # same slot not started twice
    sched = recorder.db.query("SELECT enabled, last_run FROM schedules")[0]
    assert sched["enabled"] == 0 and sched["last_run"]
    await _wait_done(recorder, started[0])


def test_ffmpeg_command_shape(recorder, tmp_path):
    cmd = recorder._ffmpeg_cmd("https://u/x.m3u8", {"Referer": "r"}, 90, tmp_path / "o.ts")
    assert cmd[cmd.index("-headers") + 1] == "Referer: r\r\n"
    assert cmd[cmd.index("-t") + 1] == "90"
    assert cmd[cmd.index("-c") : cmd.index("-c") + 2] == ["-c", "copy"]
