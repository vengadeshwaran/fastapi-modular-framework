"""schedule:list, schedule:check, schedule:history and schedule:clear-cache (read-mostly)."""

from datetime import datetime, timezone

import typer

from fastapi_modular_framework.cli.commands.runner import ask_confirmation, exit_on_error
from fastapi_modular_framework.cli.commands.spec import CommandSpec
from fastapi_modular_framework.cli.services.scheduler import open_runtime
from fastapi_modular_framework.cli.utils import console
from fastapi_modular_framework.cli.utils.errors import EXIT_FAILURE, EXIT_USAGE
from fastapi_modular_framework.core.config import get_settings


def schedule_list(
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Also show descriptions, timeouts and the next three runs."),
) -> None:
    """List registered tasks with their next run."""
    with exit_on_error(), open_runtime(get_settings()) as rt:
        tasks = rt.scheduler.tasks()
        now = datetime.now(timezone.utc)
        if not tasks:
            console.info("No scheduled tasks are registered (define them in SchedulerServiceProvider.schedule()).")
            return
        console.info(f"Scheduled tasks ({len(tasks)}):")
        for task in tasks:
            state = "enabled" if task.enabled else "DISABLED"
            nxt = task.next_run(now)
            local = nxt.astimezone(task.schedule.tz)
            queue = f" queue={task.queue_name or 'default'}" if task.queued else ""
            extras = " overlap-guard" if task.prevent_overlap else ""
            console.info(
                f"  {task.name}  [{task.expression}]  next: {nxt:%Y-%m-%d %H:%M} UTC ({local:%Y-%m-%d %H:%M %Z})  "
                f"tz={task.timezone}  {state}  mode={task.mode}{queue}{extras}"
            )
            if verbose:
                if task.description:
                    console.info(f"      {task.description}")
                console.info(f"      timeout={task.timeout or rt.settings.SCHEDULER_TASK_TIMEOUT}s  after that: "
                             + ", ".join(f"{t:%Y-%m-%d %H:%M}" for t in task.schedule.upcoming(nxt, 2)) + " UTC")


def schedule_check(
    verbose: bool = typer.Option(False, "--verbose", "-v", help="List every task."),
) -> None:
    """Check configuration, the cron library, the lock backend, history and tasks (read-only)."""
    settings = get_settings()
    console.info("Scheduler Check")
    console.info()
    console.info(f"Enabled: {'yes' if settings.SCHEDULER_ENABLED else 'no'}")
    console.info(f"Timezone: {settings.SCHEDULER_TIMEZONE}")
    console.info(f"Lock driver: {settings.SCHEDULER_LOCK_DRIVER}")
    console.info(f"History: {'enabled' if settings.SCHEDULER_HISTORY_ENABLED else 'disabled'} (retention {settings.SCHEDULER_HISTORY_RETENTION_DAYS} days)")
    if settings.SCHEDULER_LOCK_DRIVER == "redis":
        console.info(f"Redis: {settings.REDIS_HOST}:{settings.REDIS_PORT} (db {settings.REDIS_DB})")
    if settings.SCHEDULER_LOCK_DRIVER == "memory":
        console.warning("memory locks only coordinate one process; use database or redis with several instances.")
    if not settings.SCHEDULER_ENABLED:
        console.info()
        console.info("Scheduler is disabled; nothing else to check.")
        return
    from fastapi_modular_framework.scheduler.exceptions import SchedulerException
    from fastapi_modular_framework.scheduler.history import HistoryStore
    from fastapi_modular_framework.scheduler.locks import LockBackend

    problems = 0
    with exit_on_error(), open_runtime(settings) as rt:
        tasks = rt.scheduler.tasks()
        console.info(f"Cron library: OK")
        for label, resolve in (("Lock backend", LockBackend), ("History store", HistoryStore)):
            try:
                rt.container.resolve(resolve).ping()
                console.info(f"{label}: OK")
            except (SchedulerException, Exception) as exc:  # noqa: BLE001 - report, never crash a check
                problems += 1
                console.error(f"{label}: Failed ({getattr(exc, 'message', type(exc).__name__)})")
        queued = [t for t in tasks if t.queued]
        if queued and not settings.QUEUE_ENABLED:
            problems += 1
            console.error(f"{len(queued)} task(s) use queue=True but QUEUE_ENABLED is false.")
        console.info(f"Tasks: {len(tasks)} ({sum(1 for t in tasks if t.enabled)} enabled, {len(queued)} queued)")
        if verbose:
            for task in tasks:
                console.info(f"  {task.name}  [{task.expression}]  {task.timezone}")
    console.info()
    console.info("Overall Status: " + ("HEALTHY" if not problems else "UNHEALTHY"))
    if problems:
        raise typer.Exit(EXIT_FAILURE)


def schedule_history(
    task: str = typer.Option(None, "--task", "-t", help="Only this task."),
    status: str = typer.Option(None, "--status", "-s", help="Only this status: success, failed, skipped, lock_conflict, queued."),
    limit: int = typer.Option(20, "--limit", "-n", min=1, max=1000, help="Maximum rows."),
) -> None:
    """Show recent executions (newest first; never shows task arguments)."""
    from fastapi_modular_framework.scheduler.history import STATUSES, HistoryStore
    from fastapi_modular_framework.scheduler.task import validate_task_name

    if status is not None and status not in STATUSES:
        console.error(f"--status must be one of: {', '.join(STATUSES)}.")
        raise typer.Exit(EXIT_USAGE)
    if task is not None:
        try:
            validate_task_name(task)
        except ValueError as exc:
            console.error(str(exc))
            raise typer.Exit(EXIT_USAGE) from exc
    settings = get_settings()
    with exit_on_error(), open_runtime(settings) as rt:
        if not settings.SCHEDULER_HISTORY_ENABLED:
            console.info("History is disabled (SCHEDULER_HISTORY_ENABLED=false).")
            return
        rows = rt.container.resolve(HistoryStore).recent(task=task, status=status, limit=limit)
    if not rows:
        console.info("No history recorded.")
        return
    console.info(f"Scheduler history ({len(rows)} row(s), newest first; times in UTC):")
    for r in rows:
        category = f"/{r.failure_category}" if r.failure_category else ""
        duration = f"{r.duration_ms} ms" if r.duration_ms is not None else "-"
        note = f"  {r.error_summary}" if r.error_summary else ""
        console.info(
            f"  {r.started_at:%Y-%m-%d %H:%M:%S}  {r.task_name}  for {r.scheduled_for:%H:%M}  {r.status}{category}  "
            f"{r.mode}  {duration}  worker={r.worker_id}{note}"
        )
    console.info("Note: 'queued' means dispatched to the queue, not completed - see queue:failed for job outcomes.")


def schedule_clear_cache(
    task: str = typer.Option(None, "--task", "-t", help="Only clear locks of this task."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Confirm without prompting."),
) -> None:
    """Delete scheduler locks and occurrence claims (recover from a stuck lock).

    DANGEROUS while schedulers are running: a cleared claim lets an occurrence that is
    still inside its grace window run again, and a cleared overlap lock lets a second
    copy of a running task start.
    """
    from fastapi_modular_framework.scheduler.locks import LockBackend
    from fastapi_modular_framework.scheduler.task import validate_task_name

    if task is not None:
        try:
            validate_task_name(task)
        except ValueError as exc:
            console.error(str(exc))
            raise typer.Exit(EXIT_USAGE) from exc
    with exit_on_error(), open_runtime(get_settings()) as rt:
        scope = f"of task '{task}'" if task else "(all tasks)"
        console.warning(f"This removes scheduler locks and claims {scope}.")
        if not yes and not ask_confirmation("Continue?"):
            console.info("Aborted. Nothing was changed.")
            raise typer.Exit(EXIT_FAILURE)
        backend = rt.container.resolve(LockBackend)
        removed = 0
        for prefix in ("claim:", "overlap:"):
            removed += backend.clear(f"{prefix}{task}" if task else prefix)
    console.success(f"{removed} lock(s) removed.")


LIST_SPEC = CommandSpec("schedule:list", schedule_list, "List scheduled tasks and their next run.")
CHECK_SPEC = CommandSpec("schedule:check", schedule_check, "Check scheduler configuration, locks and history.")
HISTORY_SPEC = CommandSpec("schedule:history", schedule_history, "Show recent scheduled task executions.")
CLEAR_SPEC = CommandSpec("schedule:clear-cache", schedule_clear_cache, "DANGEROUS: delete scheduler locks and claims.")
