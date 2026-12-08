"""Recorder tests use a fake ffmpeg script, so no network or real ffmpeg is needed.

The fake is a Python script run by the test interpreter, so it behaves the same on Linux
and Windows (a shell script or .cmd wrapper would not: Windows can't exec one, and
terminating a wrapper leaves its child running).
"""

import asyncio
import sys
from datetime import datetime, timedelta
from pathlib import Path

import httpx
import pytest

from magyartv.channels import ChannelRegistry
from magyartv.db import Database
from magyartv.models import Channel, ResolvedStream
from magyartv.recordings import Recorder
from magyartv.resolver import Resolver

# Env knobs: FAIL=1 exits 1 with "boom" on stderr; SLEEP=n keeps running (for cancel).
FAKE_FFMPEG = """\
import os, sys, time
with open(sys.argv[-1], "wb") as f:  # last argument is the output path
    f.write(b"fake-ts-data")
if os.environ.get("FAIL"):
    print("boom", file=sys.stderr)
    sys.exit(1)
time.sleep(float(os.environ.get("SLEEP", "0")))
"""


class FakeResolver(Resolver):
    async def resolve(self, channel_id, *, force=False):
        self.channel(channel_id)
        return ResolvedStream(url="https://example.invalid/live.m3u8", headers={"Referer": "r"})


@pytest.fixture
def recorder(tmp_path, settings, monkeypatch):
    ff = tmp_path / "fake_ffmpeg.py"
    ff.write_text(FAKE_FFMPEG)
    settings.ffmpeg_path = str(ff)
    real_cmd = Recorder._ffmpeg_cmd
    monkeypatch.setattr(
        Recorder, "_ffmpeg_cmd", lambda self, *a: [sys.executable, *real_cmd(self, *a)]
    )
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
    cmd = recorder._ffmpeg_cmd(["https://u/x.m3u8"], {"Referer": "r"}, 90, tmp_path / "o.ts")
    assert cmd[cmd.index("-headers") + 1] == "Referer: r\r\n"
    assert cmd[cmd.index("-t") + 1] == "90"
    assert cmd[cmd.index("-c") : cmd.index("-c") + 2] == ["-c", "copy"]
    assert "-copyts" not in cmd


def test_ffmpeg_command_with_separate_audio(recorder, tmp_path):
    # MTVA: the video variant is silent, the sound is its own playlist.
    urls = ["https://u/video.m3u8", "https://u/audio.m3u8"]
    cmd = recorder._ffmpeg_cmd(urls, {"Referer": "r"}, 90, tmp_path / "o.ts")
    inputs = [cmd[i + 1] for i, a in enumerate(cmd) if a == "-i"]
    assert inputs == urls
    assert cmd.count("-headers") == 2  # each input sends the Referer
    assert "-copyts" in cmd  # keeps sound and picture in sync
    maps = [cmd[i + 1] for i, a in enumerate(cmd) if a == "-map"]
    assert maps == ["0:v", "1:a"]
