"""Cron expressions and timezone-aware occurrence calculation.

Parsing and evaluation are delegated to the maintained ``cronsim`` package
(optional dependency, imported lazily); this module adds the framework rules:

* exactly **five fields** (``minute hour day-of-month month day-of-week``);
  six-field/seconds expressions and ``@macros`` are rejected;
* a validated IANA timezone for every schedule;
* every result is a **UTC** ``datetime`` - local times are only used to *evaluate*
  the expression, so each occurrence has one unambiguous instant.

Supported syntax (cronsim): ``*``, lists ``1,15``, ranges ``1-5``, steps
``*/5`` and ``10-30/5``, month names ``JAN``-``DEC``, weekday names ``MON``-``SUN``
(``0`` and ``7`` are Sunday), plus ``L`` (last day of month) and ``5#2``
(second Friday). When both day-of-month and day-of-week are restricted either
may match (classic cron rule).

Daylight saving time (as implemented by cronsim, like Vixie cron):

* a wall-clock time that does not exist (spring forward) runs at the first valid
  moment after the gap;
* a fixed wall-clock time that happens twice (fall back) runs **once**;
* wildcard/step schedules (``*/30 * * * *``) keep running every interval, i.e. in
  both passes through the repeated hour - these are distinct UTC instants.
"""

from datetime import datetime, timedelta, timezone
from types import ModuleType
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi_modular_framework.scheduler.exceptions import InvalidScheduleError, SchedulerDependencyError

UTC = timezone.utc

WEEKDAYS = {
    "sunday": 0, "sun": 0, "monday": 1, "mon": 1, "tuesday": 2, "tue": 2, "wednesday": 3, "wed": 3,
    "thursday": 4, "thu": 4, "friday": 5, "fri": 5, "saturday": 6, "sat": 6,
}  # fmt: skip


def _cronsim() -> ModuleType:
    try:
        import cronsim  # noqa: PLC0415 - optional dependency, imported lazily
    except ImportError as exc:
        raise SchedulerDependencyError(
            "The scheduler needs the 'cronsim' package to evaluate cron expressions. "
            "Install it with: pip install cronsim (or pip install -r requirements-scheduler.txt)"
        ) from exc
    return cronsim


def load_timezone(name: str) -> ZoneInfo:
    """Return the IANA timezone ``name`` or raise :class:`InvalidScheduleError`."""
    if not isinstance(name, str) or not name.strip():
        raise InvalidScheduleError("The timezone must be an IANA name such as 'UTC' or 'Europe/Berlin'.")
    try:
        return ZoneInfo(name.strip())
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise InvalidScheduleError(
            "Unknown timezone. Use an IANA name such as 'UTC' or 'Europe/Berlin' "
            "(on Windows, `pip install tzdata`)."
        ) from None


def as_utc(value: datetime) -> datetime:
    """Normalise to an aware UTC datetime (naive values are rejected, not guessed)."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Scheduler datetimes must be timezone-aware.")
    return value.astimezone(UTC)


class CronSchedule:
    """A validated cron expression bound to a timezone."""

    def __init__(self, expression: str, timezone_name: str = "UTC") -> None:
        if not isinstance(expression, str):
            raise InvalidScheduleError("A cron expression must be a string.")
        fields = expression.split()
        if len(fields) != 5:
            raise InvalidScheduleError(
                "A cron expression needs exactly five fields: minute hour day-of-month month day-of-week "
                "(for example '*/5 * * * *')."
            )
        self.expression = " ".join(fields)
        self.timezone_name = timezone_name.strip()
        self.tz = load_timezone(timezone_name)
        cronsim = _cronsim()
        self._error = cronsim.CronSimError
        self._sim = cronsim.CronSim
        try:  # evaluate once: catches impossible dates such as '0 0 31 2 *'
            next(self._sim(self.expression, datetime(2026, 1, 1, tzinfo=self.tz)))
        except self._error as exc:
            raise InvalidScheduleError(f"Invalid cron expression '{self.expression}': {exc}.") from None
        except StopIteration:  # pragma: no cover - cronsim raises instead
            raise InvalidScheduleError(f"The cron expression '{self.expression}' never matches.") from None

    def __repr__(self) -> str:
        return f"CronSchedule({self.expression!r}, {self.timezone_name!r})"

    def __eq__(self, other: object) -> bool:
        return isinstance(other, CronSchedule) and (self.expression, self.timezone_name) == (
            other.expression, other.timezone_name,
        )

    def __hash__(self) -> int:
        return hash((self.expression, self.timezone_name))

    def next_after(self, moment: datetime) -> datetime:
        """First occurrence strictly after ``moment`` (UTC)."""
        local = as_utc(moment).astimezone(self.tz)
        return as_utc(next(self._sim(self.expression, local)))

    def latest_at_or_before(self, moment: datetime) -> datetime | None:
        """Most recent occurrence ``<= moment`` (UTC), or ``None`` if there is none."""
        local = (as_utc(moment) + timedelta(microseconds=1)).astimezone(self.tz)
        try:
            return as_utc(next(self._sim(self.expression, local, reverse=True)))
        except StopIteration:
            return None

    def upcoming(self, moment: datetime, count: int) -> list[datetime]:
        """The next ``count`` occurrences after ``moment`` (UTC)."""
        result: list[datetime] = []
        cursor = as_utc(moment)
        for _ in range(count):
            cursor = self.next_after(cursor)
            result.append(cursor)
        return result


# -- helpers that build expressions ---------------------------------------------------------------


def parse_time(at: str) -> tuple[int, int]:
    """``'09:30'`` -> ``(9, 30)``; anything else raises :class:`InvalidScheduleError`."""
    if not isinstance(at, str):
        raise InvalidScheduleError("A time must be a 'HH:MM' string.")
    parts = at.strip().split(":")
    if len(parts) != 2 or not all(p.isdigit() and 1 <= len(p) <= 2 for p in parts):
        raise InvalidScheduleError(f"Invalid time '{at}'. Use 24-hour 'HH:MM', for example '09:30'.")
    hour, minute = int(parts[0]), int(parts[1])
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise InvalidScheduleError(f"Invalid time '{at}'. Hours are 0-23 and minutes 0-59.")
    return hour, minute


def weekday_number(day: str | int) -> int:
    """``'monday'``/``'mon'``/``1`` -> ``1`` (Sunday is 0)."""
    if isinstance(day, bool):
        raise InvalidScheduleError("Invalid weekday.")
    if isinstance(day, int):
        if 0 <= day <= 6:
            return day
        raise InvalidScheduleError("A weekday number must be 0 (Sunday) to 6 (Saturday).")
    if isinstance(day, str) and day.strip().lower() in WEEKDAYS:
        return WEEKDAYS[day.strip().lower()]
    raise InvalidScheduleError("Invalid weekday. Use 'monday'..'sunday' (or 'mon'..'sun'), or 0-6.")


def weekdays_expression(days: list[str | int], at: str = "00:00") -> str:
    hour, minute = parse_time(at)
    numbers = sorted({weekday_number(d) for d in days})
    if not numbers:
        raise InvalidScheduleError("Give at least one weekday.")
    return f"{minute} {hour} * * {','.join(str(n) for n in numbers)}"


def monthly_expression(day: int, at: str = "00:00") -> str:
    if isinstance(day, bool) or not isinstance(day, int) or not 1 <= day <= 31:
        raise InvalidScheduleError("The day of the month must be an integer from 1 to 31.")
    hour, minute = parse_time(at)
    return f"{minute} {hour} {day} * *"
