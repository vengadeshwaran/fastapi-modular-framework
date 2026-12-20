"""schedule:run (one tick) and schedule:work (continuous) - independent processes."""

import asyncio
import signal
from typing import TYPE_CHECKING

import typer

from fastapi_modular_framework.cli.commands.runner import exit_on_error
from fastapi_modular_framework.cli.commands.spec import CommandSpec
from fastapi_modular_framework.cli.services.scheduler import open_runtime
from fastapi_modular_framework.cli.utils import console
from fastapi_modular_framework.cli.utils.errors import EXIT_FAILURE, EXIT_USAGE
from fastapi_modular_framework.core.config import get_settings

if TYPE_CHECKING:  # imported lazily: scheduler modules load only when a scheduler command runs
    from fastapi_modular_framework.scheduler.runner import RunOutcome, SchedulerRunner
    from fastapi_modular_framework.scheduler.worker import SchedulerWorker


def _runner(runtime) -> "SchedulerRunner":  # type: ignore[no-untyped-def]
    from fastapi_modular_framework.scheduler.runner import SchedulerRunner

    return runtime.container.resolve(SchedulerRunner)


def describe(outcome: "RunOutcome") -> str:
    extra = f" ({outcome.failure_category})" if outcome.failure_category else ""
    note = f" - {outcome.summary}" if outcome.summary else ""
    return f"{outcome.task_name}  {outcome.status}{extra}  {outcome.duration_ms or 0} ms{note}"


async def _run_once(runner: "SchedulerRunner") -> "list[RunOutcome]":
    loop = asyncio.get_running_loop()
    task = asyncio.ensure_future(runner.run_once())
    installed: list[signal.Signals] = []
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, task.cancel)
            installed.append(sig)
        except (NotImplementedError, RuntimeError):
            pass
    try:
        return await task
    finally:
        for sig in installed:
            loop.remove_signal_handler(sig)


def schedule_run(
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Print the result of every task."),
) -> None:
    """Run every task that is due right now, then exit (safe to call from cron every minute)."""
    from fastapi_modular_framework.scheduler.exceptions import SchedulerException

    settings = get_settings()
    with exit_on_error(), open_runtime(settings, quiet=not verbose) as runtime:
        runner = _runner(runtime)
        try:
            outcomes = asyncio.run(_run_once(runner))
            asyncio.run(runner.housekeeping())
        except SchedulerException as exc:
            console.error(exc.message)
            raise typer.Exit(EXIT_FAILURE) from exc
        except asyncio.CancelledError:
            console.error("Interrupted: running tasks were cancelled.")
            raise typer.Exit(EXIT_FAILURE) from None
    if not outcomes:
        console.info("No tasks are due.")
        return
    for outcome in outcomes:
        if verbose or outcome.status != "success":
            console.info(describe(outcome))
    failed = [o for o in outcomes if o.failed]
    console.info(f"{len(outcomes)} task(s) handled: " + ", ".join(f"{n} {s}" for s, n in sorted(_tally(outcomes).items())) + ".")
    if failed:
        raise typer.Exit(EXIT_FAILURE)


def _tally(outcomes: "list[RunOutcome]") -> dict[str, int]:
    counts: dict[str, int] = {}
    for outcome in outcomes:
        counts[outcome.status] = counts.get(outcome.status, 0) + 1
    return counts


async def run_worker(worker: "SchedulerWorker", *, install_signals: bool = True):  # type: ignore[no-untyped-def]
    """Run until done; SIGTERM/SIGINT stop gracefully (a second one cancels running tasks)."""
    loop = asyncio.get_running_loop()
    installed: list[signal.Signals] = []
    if install_signals:
        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                loop.add_signal_handler(sig, worker.request_stop, f"received {sig.name}")
                installed.append(sig)
            except (NotImplementedError, RuntimeError):  # e.g. Windows
                pass
    try:
        return await worker.run()
    finally:
        for sig in installed:
            loop.remove_signal_handler(sig)


def schedule_work(
    interval: float = typer.Option(None, "--interval", help="Seconds between polls (default: SCHEDULER_POLL_INTERVAL)."),
    once: bool = typer.Option(False, "--once", help="Check for due tasks once, run them, then exit."),
    max_time: int = typer.Option(None, "--max-time", help="Stop after this many seconds."),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Show scheduler logs while running."),
) -> None:
    """Run the scheduler continuously (SIGTERM/SIGINT finish running tasks first)."""
    from fastapi_modular_framework.scheduler.exceptions import SchedulerException
    from fastapi_modular_framework.scheduler.worker import SchedulerWorker

    settings = get_settings()
    for label, value, minimum in (("--interval", interval, 0.1), ("--max-time", max_time, 1)):
        if value is not None and value < minimum:
            console.error(f"{label} must be at least {minimum}.")
            raise typer.Exit(EXIT_USAGE)
    if interval is not None and interval > settings.SCHEDULER_MISFIRE_GRACE:
        console.error(f"--interval must not exceed SCHEDULER_MISFIRE_GRACE ({settings.SCHEDULER_MISFIRE_GRACE}s).")
        raise typer.Exit(EXIT_USAGE)
    with exit_on_error(), open_runtime(settings, quiet=not verbose) as runtime:
        runner = _runner(runtime)
        worker = SchedulerWorker(
            runner,
            poll_interval=interval if interval is not None else settings.SCHEDULER_POLL_INTERVAL,
            once=once,
            max_time=max_time,
        )
        console.info(
            f"Scheduler worker started: {len(runtime.scheduler.tasks())} task(s), "
            f"poll every {worker.poll_interval:g}s, locks={settings.SCHEDULER_LOCK_DRIVER}. Press Ctrl+C to stop gracefully."
        )
        try:
            stats = asyncio.run(run_worker(worker))
        except SchedulerException as exc:
            console.error(exc.message)
            raise typer.Exit(EXIT_FAILURE) from exc
    console.info(f"Scheduler stopped ({stats.stop_reason}): ticks={stats.ticks} tasks_run={stats.started} failed={stats.failed}")


RUN_SPEC = CommandSpec("schedule:run", schedule_run, "Run the tasks that are due now, then exit.")
WORK_SPEC = CommandSpec("schedule:work", schedule_work, "Run the scheduler continuously.")
