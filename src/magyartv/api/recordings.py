"""Recording schedules and finished recordings."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, field_validator

from ..recordings.schedule import mask_to_weekdays, next_start, weekdays_to_mask
from .deps import require_auth, state

router = APIRouter(prefix="/api", dependencies=[Depends(require_auth)])

NO_FFMPEG = (
    "Recording needs ffmpeg. Install it and put it on PATH, or set MAGYARTV_FFMPEG_PATH, "
    "then restart the server."
)


def _require_ffmpeg(request: Request) -> None:
    if not state(request).recorder.ffmpeg_available():
        raise HTTPException(503, NO_FFMPEG)


@router.get("/recorder")
async def recorder_status(request: Request) -> dict:
    """Whether recording can work, so the UI can disable it."""
    available = state(request).recorder.ffmpeg_available()
    return {"available": available, "detail": None if available else NO_FFMPEG}


class ScheduleIn(BaseModel):
    channel_id: str
    title: str = ""
    start_time: str = Field(description="ISO datetime for one-off, HH:MM for repeating")
    duration_minutes: int = Field(gt=0, le=24 * 60)
    weekdays: list[str] = Field(default_factory=list, description="e.g. ['mon','wed']")

    @field_validator("weekdays")
    @classmethod
    def _days(cls, v: list[str]) -> list[str]:
        try:
            weekdays_to_mask(v)
        except ValueError as e:
            raise ValueError("weekdays must be mon..sun") from e
        return v


class RecordNow(BaseModel):
    channel_id: str
    duration_minutes: int = Field(gt=0, le=24 * 60)
    title: str = ""


def _schedule_out(r) -> dict:
    now = datetime.now().astimezone()
    nxt = next_start(r["start_time"], r["weekdays"], now) if r["enabled"] else None
    return {
        "id": r["id"],
        "channel_id": r["channel_id"],
        "title": r["title"],
        "start_time": r["start_time"],
        "duration_minutes": r["duration_s"] // 60,
        "weekdays": mask_to_weekdays(r["weekdays"]),
        "enabled": bool(r["enabled"]),
        "next_start": nxt.isoformat() if nxt else None,
    }


@router.get("/schedules")
async def list_schedules(request: Request) -> list[dict]:
    rows = state(request).db.query("SELECT * FROM schedules ORDER BY id")
    return [_schedule_out(r) for r in rows]


@router.post("/schedules", status_code=201)
async def create_schedule(body: ScheduleIn, request: Request) -> dict:
    _require_ffmpeg(request)
    st = state(request)
    if st.registry.get(body.channel_id) is None:
        raise HTTPException(404, "unknown channel")
    mask = weekdays_to_mask(body.weekdays)
    try:
        if mask:
            hh, mm = body.start_time.split(":")[:2]
            start = f"{int(hh):02d}:{int(mm):02d}"
        else:
            start = datetime.fromisoformat(body.start_time).isoformat()
    except ValueError as e:
        raise HTTPException(422, "start_time must be HH:MM (repeating) or ISO datetime") from e
    new_id = st.db.execute(
        "INSERT INTO schedules (channel_id, title, start_time, duration_s, weekdays) "
        "VALUES (?, ?, ?, ?, ?)",
        (body.channel_id, body.title, start, body.duration_minutes * 60, mask),
    )
    return _schedule_out(st.db.query("SELECT * FROM schedules WHERE id = ?", (new_id,))[0])


@router.delete("/schedules/{schedule_id}", status_code=204)
async def delete_schedule(schedule_id: int, request: Request) -> None:
    state(request).db.execute("DELETE FROM schedules WHERE id = ?", (schedule_id,))


@router.get("/recordings")
async def list_recordings(request: Request) -> list[dict]:
    rows = state(request).db.query("SELECT * FROM recordings ORDER BY started_at DESC LIMIT 200")
    out = []
    for r in rows:
        p = Path(r["path"])
        out.append(
            {
                **{
                    k: r[k]
                    for k in (
                        "id",
                        "channel_id",
                        "title",
                        "started_at",
                        "ended_at",
                        "status",
                        "error",
                    )
                },
                "size_bytes": p.stat().st_size if p.exists() else 0,
                "download": f"/api/recordings/{r['id']}/file" if p.exists() else None,
            }
        )
    return out


@router.post("/recordings", status_code=201)
async def record_now(body: RecordNow, request: Request) -> dict:
    _require_ffmpeg(request)
    st = state(request)
    if st.registry.get(body.channel_id) is None:
        raise HTTPException(404, "unknown channel")
    rec_id = await st.recorder.start(body.channel_id, body.duration_minutes * 60, body.title)
    return {"id": rec_id}


@router.post("/recordings/{rec_id}/cancel")
async def cancel_recording(rec_id: int, request: Request) -> dict:
    if not await state(request).recorder.cancel(rec_id):
        raise HTTPException(404, "not recording")
    return {"id": rec_id, "status": "cancelled"}


def _recording_path(request: Request, rec_id: int) -> Path:
    st = state(request)
    rows = st.db.query("SELECT path FROM recordings WHERE id = ?", (rec_id,))
    if not rows:
        raise HTTPException(404, "no such recording")
    p = Path(rows[0]["path"]).resolve()
    root = st.settings.recordings_path.resolve()
    if not p.is_relative_to(root):
        raise HTTPException(403, "outside recordings dir")
    return p


@router.get("/recordings/{rec_id}/file")
async def download(rec_id: int, request: Request) -> FileResponse:
    p = _recording_path(request, rec_id)
    if not p.exists():
        raise HTTPException(404, "file missing")
    return FileResponse(p, media_type="video/mp2t", filename=p.name)


@router.delete("/recordings/{rec_id}", status_code=204)
async def delete_recording(rec_id: int, request: Request) -> None:
    p = _recording_path(request, rec_id)
    await state(request).recorder.cancel(rec_id)
    p.unlink(missing_ok=True)
    state(request).db.execute("DELETE FROM recordings WHERE id = ?", (rec_id,))
