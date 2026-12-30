"""When a schedule runs: every so often, at a time of day (on chosen weekdays), or once.

Times are local times without a zone, as on the clock on the wall. The system turns them into a moment
(`datetime.timestamp`), so 07:30 stays 07:30 when daylight saving begins or ends and after a journey. A time that
the clock skips (02:30 on one night in spring) comes an hour later; one that comes twice counts the first time.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta
from typing import Any

MOMENT = "%Y-%m-%dT%H:%M"
# A run this long after its time is one that was made up for, and the entry says so
LATE_SECONDS = 600


def _at(day: datetime, clock: str) -> float:
    hour, minute = map(int, clock.split(":"))
    return day.replace(hour=hour, minute=minute, second=0, microsecond=0, fold=0).timestamp()


def moment(text: str) -> float:
    """The moment of a local date and time ("2026-12-31T07:30"). ValueError: no such date."""
    try:
        return datetime.strptime(text, MOMENT).timestamp()
    except (OverflowError, OSError):  # too long ago for this system
        raise ValueError(text) from None


def upcoming(row: dict[str, Any], now: float) -> float | None:
    """The next regular time after `now`. None: there is none (once, and that time is over; or no time at all)."""
    if row.get("once"):
        then = moment(row["once"])
        return then if then > now else None
    if row.get("at"):
        if hasattr(time, "tzset"):
            time.tzset()  # the computer may be in another time zone than when Studio started
        today = datetime.fromtimestamp(now)
        days = row.get("days") or range(7)
        # Eight days: today's time may be over, and it is the only day
        return next(then for n in range(9) if (day := today + timedelta(days=n)).weekday() in days
                    and (then := _at(day, row["at"])) > now)
    return now + row["minutes"] * 60 if row.get("minutes") else None


def missed(row: dict[str, Any], now: float) -> float | None:
    """The regular time this run makes up for, when it is long over (Studio was closed, on battery or busy)."""
    due = row.get("next") or 0
    timed = row.get("at") or row.get("once")
    return due if timed and due and not row.get("tries") and now - due > LATE_SECONDS else None
