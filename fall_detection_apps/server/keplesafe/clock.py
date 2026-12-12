"""Time. Every stored timestamp uses one fixed offset (Taiwan, +08:00, has no daylight saving),
so ISO strings sort and compare correctly as text. Tests use FakeClock to move time by hand."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

_tz = timezone(timedelta(hours=8))


def set_offset(text: str) -> None:
    """Changes the offset from "+08:00" style text (TZ_OFFSET in .env)."""
    global _tz
    sign = -1 if text.strip().startswith("-") else 1
    hours, _, minutes = text.strip().lstrip("+-").partition(":")
    _tz = timezone(sign * timedelta(hours=int(hours), minutes=int(minutes or 0)))


def tz() -> timezone:
    return _tz


def iso(dt: datetime) -> str:
    """2026-12-10T14:03:10.470+08:00"""
    return dt.astimezone(_tz).isoformat(timespec="milliseconds")


def iso_minute(dt: datetime) -> str:
    """The start of the minute: 2026-12-10T14:03:00+08:00 (activity_minutes.minute_start)."""
    return dt.astimezone(_tz).replace(second=0, microsecond=0).isoformat(timespec="seconds")


def parse(text: str) -> datetime:
    dt = datetime.fromisoformat(text)
    return dt if dt.tzinfo else dt.replace(tzinfo=_tz)


class Clock:
    def now(self) -> datetime:
        return datetime.now(_tz)


class FakeClock(Clock):
    """A clock that only moves when told to."""

    def __init__(self, start: datetime | None = None):
        self.t = start or datetime(2026, 12, 10, 14, 0, 0, tzinfo=_tz)

    def now(self) -> datetime:
        return self.t

    def advance(self, seconds: float) -> datetime:
        self.t += timedelta(seconds=seconds)
        return self.t
