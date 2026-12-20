"""queue:work - run a background worker (an independent process)."""

import asyncio
import signal

import typer

from fastapi_modular_framework.cli.commands.runner import exit_on_error
from fastapi_modular_framework.cli.commands.spec import CommandSpec
from fastapi_modular_framework.cli.services.queue import open_runtime
from fastapi_modular_framework.cli.utils import console
from fastapi_modular_framework.cli.utils.errors import EXIT_FAILURE, EXIT_USAGE, CLIError
from fastapi_modular_framework.core.config import get_settings
from fastapi_modular_framework.queue.exceptions import QueueException
from fastapi_modular_framework.queue.job import validate_queue_name
from fastapi_modular_framework.queue.worker import Worker, WorkerStats


async def run_worker(worker: Worker, *, install_signals: bool = True) -> WorkerStats:
    """Run ``worker`` until done; SIGTERM/SIGINT request a graceful stop."""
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


def queue_work(
    queue: str = typer.Option(None, "--queue", "-q", help="Queue(s) to process, comma separated (default: QUEUE_DEFAULT)."),
    sleep: float = typer.Option(None, "--sleep", help="Seconds to wait when no job is ready (default: QUEUE_WORKER_SLEEP)."),
    tries: int = typer.Option(None, "--tries", help="Default max attempts for jobs that set none (default: QUEUE_MAX_ATTEMPTS)."),
    timeout: int = typer.Option(None, "--timeout", help="Default job timeout in seconds (default: QUEUE_JOB_TIMEOUT)."),
    max_jobs: int = typer.Option(None, "--max-jobs", help="Stop after processing this many jobs."),
    max_time: int = typer.Option(None, "--max-time", help="Stop after this many seconds."),
    once: bool = typer.Option(False, "--once", help="Process at most one job, then exit."),
) -> None:
    """Process queued jobs until stopped (SIGTERM/SIGINT finish the current job first)."""
    settings = get_settings()
    with exit_on_error():
        names = [validate_queue_name(n.strip()) for n in (queue or settings.QUEUE_DEFAULT).split(",") if n.strip()]
    for label, value, minimum in (
        ("--sleep", sleep, 0.01), ("--tries", tries, 1), ("--timeout", timeout, 1),
        ("--max-jobs", max_jobs, 1), ("--max-time", max_time, 1),
    ):
        if value is not None and value < minimum:
            console.error(f"{label} must be at least {minimum}.")
            raise typer.Exit(EXIT_USAGE)

    with exit_on_error(), open_runtime(settings, quiet=False) as runtime:
        worker = Worker(
            runtime.manager,
            runtime.container,
            queues=names,
            sleep=sleep if sleep is not None else settings.QUEUE_WORKER_SLEEP,
            tries=tries,
            timeout=timeout if timeout is not None else settings.QUEUE_JOB_TIMEOUT,
            max_jobs=max_jobs,
            max_time=max_time,
            once=once,
        )
        console.info(
            f"Queue worker started: driver={settings.QUEUE_DRIVER}, queues={','.join(names)}"
            f"{' (once)' if once else ''}. Press Ctrl+C to stop gracefully."
        )
        try:
            stats = asyncio.run(run_worker(worker))
        except QueueException as exc:
            console.error(exc.message)
            raise typer.Exit(EXIT_FAILURE) from exc
    console.info(
        f"Worker stopped ({stats.stop_reason}): processed={stats.processed} "
        f"succeeded={stats.succeeded} retried={stats.retried} failed={stats.failed}"
    )
    if worker.stopping and "timed out" in stats.stop_reason:
        raise typer.Exit(EXIT_FAILURE)


SPEC = CommandSpec(
    name="queue:work",
    callback=queue_work,
    help="Run a background queue worker.",
)
