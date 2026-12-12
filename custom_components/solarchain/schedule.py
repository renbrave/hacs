"""When an appliance's suggested routine starts next. Pure: no Home Assistant
import, so it is tested on its own.

A routine (GET home/sites/{id}/routines) has `appliance_id`, `days`
(`daily`, `weekdays` or `weekends`) and `start`, a local `HH:MM` on the home's
wall clock. An appliance has one `daily` routine, or one per day type when
weekdays and weekends start at different times.
"""

from collections.abc import Iterable, Mapping
from datetime import UTC, date, datetime, time, timedelta, tzinfo
import re
from typing import Any, NamedTuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

HHMM = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
DAY_RULES = ("daily", "weekdays", "weekends")
# The backend reads a home without a (known) time zone as Chilean.
FALLBACK_TIMEZONE = "America/Santiago"
# Every rule has a day in any 7 consecutive days; one more covers today's start
# having passed.
LOOKAHEAD_DAYS = 8


class NextRun(NamedTuple):
    """The next start and the routine it comes from."""

    # The instant, in UTC: a local datetime in a repeated (fall back) hour
    # never compares equal to one in another zone, and same-zone arithmetic
    # runs on the wall clock, so local times stay inside this module.
    start: datetime
    routine: Mapping[str, Any]


def home_zone(tz_name: str | None) -> tzinfo:
    """The home's zone; America/Santiago when missing or unknown."""
    for name in (tz_name, FALLBACK_TIMEZONE):
        if not name:
            continue
        try:
            return ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError):
            continue
    return UTC


def runs_on(days: str, day: date) -> bool:
    """Whether a routine for `days` applies on local `day`."""
    weekend = day.weekday() >= 5
    if days == "daily":
        return True
    if days == "weekdays":
        return not weekend
    if days == "weekends":
        return weekend
    return False


def local_start(day: date, hhmm: str, tz: tzinfo) -> datetime:
    """The UTC instant of local `day` at `hhmm` on the home's wall clock.

    As in the backend (smarthome._local_at): a time the clocks skip (spring
    forward) reads with the offset before the jump, so it lands that much
    later on the new wall clock; a repeated time (fall back) is its first
    occurrence.
    """
    hours, minutes = (int(part) for part in hhmm.split(":"))
    return datetime.combine(day, time(hours, minutes)).replace(tzinfo=tz).astimezone(UTC)


def next_run(
    routines: Iterable[Any] | None,
    appliance_id: str,
    now: datetime,
    tz_name: str | None,
) -> NextRun | None:
    """The first start of `appliance_id`'s routines strictly after `now`
    (aware; a naive one is read as UTC), worked out on the home's wall clock
    in `tz_name`; None without a usable routine."""
    if not routines:
        return None
    mine = [
        r
        for r in routines
        if isinstance(r, Mapping)
        and r.get("appliance_id") == appliance_id
        and r.get("days") in DAY_RULES
        and isinstance(r.get("start"), str)
        and HHMM.match(r["start"])
    ]
    if not mine:
        return None
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    tz = home_zone(tz_name)
    today = now.astimezone(tz).date()
    for offset in range(LOOKAHEAD_DAYS):
        day = today + timedelta(days=offset)
        upcoming = [
            NextRun(start, r)
            for r in mine
            if runs_on(r["days"], day) and (start := local_start(day, r["start"], tz)) > now
        ]
        if upcoming:
            return min(upcoming, key=lambda run: run.start)
    return None


def next_routine_start(
    routines: Iterable[Any] | None,
    appliance_id: str,
    now: datetime,
    tz_name: str | None,
) -> datetime | None:
    """The next suggested start of an appliance (UTC), or None."""
    run = next_run(routines, appliance_id, now, tz_name)
    return run.start if run else None
