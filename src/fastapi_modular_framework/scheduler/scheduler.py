"""The scheduler: a task registry plus the developer-facing definition API.

    scheduler = Scheduler()                       # app.state / container instance in the framework

    @scheduler.task(name="daily-report", schedule="0 9 * * *")
    async def generate_daily_report(): ...

    scheduler.daily_at("09:00", name="digest", prevent_overlap=True)(send_digest)
    scheduler.task(name="monthly", schedule="0 9 1 * *", queue=True)(send_monthly_report)

``Scheduler`` holds no module-level state; every application (and test) has its own.
It only *defines* tasks - running them is :class:`~fastapi_modular_framework.scheduler.runner.SchedulerRunner`.
"""

from collections.abc import Callable
from typing import Any

from fastapi_modular_framework.scheduler.cron import CronSchedule, monthly_expression, parse_time, weekdays_expression
from fastapi_modular_framework.scheduler.registry import TaskRegistry
from fastapi_modular_framework.scheduler.task import TaskDefinition, default_name

Decorator = Callable[[Callable[..., Any]], Callable[..., Any]]


def _first_line(doc: str | None) -> str:
    lines = (doc or "").strip().splitlines()
    return lines[0].strip() if lines else ""


class Scheduler:
    def __init__(self, timezone: str = "UTC", *, registry: TaskRegistry | None = None) -> None:
        self.timezone = timezone
        CronSchedule("* * * * *", timezone)  # validate the default timezone (and the cron package) early
        self.registry = registry or TaskRegistry()

    # -- defining tasks -----------------------------------------------------------------------
    def task(
        self,
        name: str | None = None,
        schedule: str | None = None,
        *,
        description: str = "",
        enabled: bool = True,
        timeout: int | None = None,
        timezone: str | None = None,
        queue: bool | str = False,
        prevent_overlap: bool = False,
        lock_ttl: int | None = None,
        args: tuple[Any, ...] = (),
        kwargs: dict[str, Any] | None = None,
        handler: Callable[..., Any] | None = None,
    ) -> Decorator | TaskDefinition:
        """Register a task. Used as a decorator, or pass ``handler=`` to register directly.

        ``schedule`` is a five-field cron expression. ``args``/``kwargs`` are fixed values
        passed to the handler (they are never logged or stored); other handler parameters
        are injected from the container by type annotation.
        """

        def register(function: Callable[..., Any]) -> Callable[..., Any]:
            definition = self._definition(
                function, name, schedule, description, enabled, timeout, timezone, queue,
                prevent_overlap, lock_ttl, args, kwargs,
            )
            self.registry.register(definition)
            return function

        if handler is not None:
            register(handler)
            return self.registry.get(name or default_name(handler))
        return register

    def _definition(
        self,
        function: Callable[..., Any],
        name: str | None,
        schedule: str | None,
        description: str,
        enabled: bool,
        timeout: int | None,
        timezone: str | None,
        queue: bool | str,
        prevent_overlap: bool,
        lock_ttl: int | None,
        args: tuple[Any, ...],
        kwargs: dict[str, Any] | None,
    ) -> TaskDefinition:
        if schedule is None:
            from fastapi_modular_framework.scheduler.exceptions import InvalidScheduleError

            raise InvalidScheduleError("A task needs a schedule (a five-field cron expression).")
        return TaskDefinition(
            name=name if name is not None else default_name(function),
            schedule=CronSchedule(schedule, timezone or self.timezone),
            handler=function,
            description=description or _first_line(function.__doc__),
            enabled=enabled,
            timeout=timeout,
            queue=queue,
            prevent_overlap=prevent_overlap,
            lock_ttl=lock_ttl,
            args=tuple(args),
            kwargs=dict(kwargs or {}),
        )

    # -- helpers: each returns a decorator, like task() ------------------------------------------
    def cron(self, expression: str, **options: Any) -> Decorator:
        """Same as ``task(schedule=expression, ...)``."""
        return self.task(schedule=expression, **options)  # type: ignore[return-value]

    def every_minute(self, **options: Any) -> Decorator:
        return self.cron("* * * * *", **options)

    def every_five_minutes(self, **options: Any) -> Decorator:
        return self.cron("*/5 * * * *", **options)

    def every_ten_minutes(self, **options: Any) -> Decorator:
        return self.cron("*/10 * * * *", **options)

    def every_fifteen_minutes(self, **options: Any) -> Decorator:
        return self.cron("*/15 * * * *", **options)

    def every_thirty_minutes(self, **options: Any) -> Decorator:
        return self.cron("*/30 * * * *", **options)

    def hourly(self, **options: Any) -> Decorator:
        return self.hourly_at(0, **options)

    def hourly_at(self, minute: int, **options: Any) -> Decorator:
        if isinstance(minute, bool) or not isinstance(minute, int) or not 0 <= minute <= 59:
            from fastapi_modular_framework.scheduler.exceptions import InvalidScheduleError

            raise InvalidScheduleError("The minute must be an integer from 0 to 59.")
        return self.cron(f"{minute} * * * *", **options)

    def daily(self, **options: Any) -> Decorator:
        return self.daily_at("00:00", **options)

    def daily_at(self, at: str, **options: Any) -> Decorator:
        hour, minute = parse_time(at)
        return self.cron(f"{minute} {hour} * * *", **options)

    def weekly(self, **options: Any) -> Decorator:
        return self.weekly_on("sunday", "00:00", **options)

    def weekly_on(self, day: str | int, at: str = "00:00", **options: Any) -> Decorator:
        return self.cron(weekdays_expression([day], at), **options)

    def on_weekdays(self, days: list[str | int], at: str = "00:00", **options: Any) -> Decorator:
        """Several weekdays at one time, e.g. ``on_weekdays(["mon", "wed", "fri"], "08:30")``."""
        return self.cron(weekdays_expression(days, at), **options)

    def weekdays(self, at: str = "00:00", **options: Any) -> Decorator:
        """Monday to Friday."""
        return self.cron(weekdays_expression([1, 2, 3, 4, 5], at), **options)

    def monthly(self, **options: Any) -> Decorator:
        return self.monthly_on(1, "00:00", **options)

    def monthly_on(self, day: int, at: str = "00:00", **options: Any) -> Decorator:
        """Day ``1``-``31`` of each month (months without that day are skipped)."""
        return self.cron(monthly_expression(day, at), **options)

    # -- inspection ---------------------------------------------------------------------------
    def tasks(self) -> list[TaskDefinition]:
        return self.registry.all()

    def get(self, name: str) -> TaskDefinition:
        return self.registry.get(name)
