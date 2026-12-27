"""Schedules: turning a user's choice into the next run time, correct across DST changes."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from croniter import croniter


class ScheduleError(ValueError):
    """The schedule cannot be understood; the message is shown to the user."""


def to_cron(config: dict[str, Any]) -> str:
    """Translate the daily/weekly/monthly choices to cron. Custom schedules pass through."""
    mode = config.get("mode")
    if mode == "cron":
        expression = " ".join(str(config.get("cron", "")).split())
        if len(expression.split(" ")) != 5 or not croniter.is_valid(expression):
            raise ScheduleError("Enter a cron expression with five fields, for example 0 9 * * 1-5")
        return expression
    try:
        hour, minute = (int(p) for p in str(config.get("time", "09:00")).split(":"))
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            raise ValueError
    except ValueError as exc:
        raise ScheduleError("Enter a time such as 09:00") from exc
    if mode == "hourly":
        return f"{minute} * * * *"
    if mode == "daily":
        return f"{minute} {hour} * * *"
    if mode == "weekly":
        days = sorted({int(d) for d in config.get("weekdays", [])})
        if not days or not all(0 <= d <= 6 for d in days):
            raise ScheduleError("Choose at least one day of the week")
        return f"{minute} {hour} * * {','.join(map(str, days))}"
    if mode == "monthly":
        day = int(config.get("day", 1))
        if not 1 <= day <= 31:
            raise ScheduleError("Choose a day between 1 and 31")
        return f"{minute} {hour} {'L' if day == 31 else day} * *"
    raise ScheduleError("Choose how often this should run")


def next_run(config: dict[str, Any], after: datetime) -> datetime | None:
    """The first run strictly after ``after``, or None when a one-time schedule is over."""
    try:
        zone = ZoneInfo(str(config.get("timezone") or "UTC"))
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ScheduleError("Unknown time zone") from exc
    if config.get("mode") == "once":
        try:
            when = datetime.fromisoformat(str(config.get("at", "")))
        except ValueError as exc:
            raise ScheduleError("Enter a date and time") from exc
        when = when if when.tzinfo else when.replace(tzinfo=zone)
        when = when.astimezone(UTC)
        return when if when > after else None
    found = croniter(to_cron(config), after.astimezone(zone)).get_next(datetime)
    return found.astimezone(UTC)
