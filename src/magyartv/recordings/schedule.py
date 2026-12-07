"""Pure scheduling maths, kept separate so it can be tested without a clock or ffmpeg.

One-off schedules store ``start_time`` as an ISO datetime. Repeating schedules store
``HH:MM`` in server-local time plus a weekday bitmask (Mon=1, Tue=2 ... Sun=64).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta

WEEKDAY_NAMES = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def weekdays_to_mask(days: list[str]) -> int:
    mask = 0
    for d in days:
        mask |= 1 << WEEKDAY_NAMES.index(d.lower()[:3])
    return mask


def mask_to_weekdays(mask: int) -> list[str]:
    return [name for i, name in enumerate(WEEKDAY_NAMES) if mask & (1 << i)]


@dataclass(frozen=True)
class Slot:
    start: datetime
    end: datetime

    def remaining(self, now: datetime) -> int:
        return max(0, int((self.end - now).total_seconds()))


def _local(dt: datetime, tz) -> datetime:
    return dt.replace(tzinfo=tz) if dt.tzinfo is None else dt.astimezone(tz)


def active_slot(start_time: str, duration_s: int, weekdays: int, now: datetime) -> Slot | None:
    """Return the slot that is running at ``now`` (tz-aware), or None."""
    tz = now.tzinfo
    duration = timedelta(seconds=duration_s)
    if weekdays == 0:
        start = _local(datetime.fromisoformat(start_time), tz)
        return Slot(start, start + duration) if start <= now < start + duration else None

    hh, mm = (int(x) for x in start_time.split(":")[:2])
    # A slot that started yesterday may still be running past midnight.
    for days_back in range(0, 2):
        day = (now - timedelta(days=days_back)).date()
        if not weekdays & (1 << day.weekday()):
            continue
        start = datetime.combine(day, time(hh, mm), tzinfo=tz)
        if start <= now < start + duration:
            return Slot(start, start + duration)
    return None


def next_start(start_time: str, weekdays: int, now: datetime) -> datetime | None:
    tz = now.tzinfo
    if weekdays == 0:
        start = _local(datetime.fromisoformat(start_time), tz)
        return start if start > now else None
    hh, mm = (int(x) for x in start_time.split(":")[:2])
    for days_ahead in range(0, 8):
        day = (now + timedelta(days=days_ahead)).date()
        start = datetime.combine(day, time(hh, mm), tzinfo=tz)
        if weekdays & (1 << day.weekday()) and start > now:
            return start
    return None
