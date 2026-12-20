"""Queue administration commands: queue:failed, queue:retry, queue:forget,
queue:flush and queue:check.

None of them prints a job payload; failed jobs are shown by id, class, queue,
attempts, exception class and a sanitized message only.
"""

import typer

from fastapi_modular_framework.cli.commands.runner import ask_confirmation, exit_on_error
from fastapi_modular_framework.cli.commands.spec import CommandSpec
from fastapi_modular_framework.cli.services.queue import open_runtime
from fastapi_modular_framework.cli.utils import console
from fastapi_modular_framework.cli.utils.errors import EXIT_FAILURE
from fastapi_modular_framework.core.config import get_settings
from fastapi_modular_framework.queue.exceptions import FailedJobNotFoundError, QueueException

YES = typer.Option(False, "--yes", "-y", help="Confirm without prompting (required without a terminal).")


def _fail(exc: QueueException) -> typer.Exit:
    console.error(exc.message)
    return typer.Exit(EXIT_FAILURE)


def queue_failed(limit: int = typer.Option(50, "--limit", "-n", min=1, max=1000, help="Maximum rows.")) -> None:
    """List failed jobs (never shows payloads)."""
    with exit_on_error(), open_runtime(get_settings()) as rt:
        try:
            records = rt.manager.failed.all(limit)
            total = rt.manager.failed.count()
        except QueueException as exc:
            raise _fail(exc) from exc
    if not records:
        console.info("No failed jobs.")
        return
    console.info(f"Failed jobs ({len(records)} of {total}, newest first):")
    for r in records:
        console.info(
            f"  {r.id}  {r.name}  queue={r.queue}  attempts={r.attempts}  "
            f"{r.exception_class}: {r.error_message}  [{r.failed_at:%Y-%m-%d %H:%M:%S} UTC]"
        )
    console.info("Retry with: python manage.py queue:retry <id>   (or without an id for all)")


def queue_retry(
    job_id: str = typer.Argument(None, metavar="[JOB_ID]", help="Failed job id; omit to retry ALL failed jobs."),
    yes: bool = YES,
) -> None:
    """Put one failed job (or all of them) back on the queue with attempts reset."""
    with exit_on_error(), open_runtime(get_settings()) as rt:
        try:
            if job_id:
                rt.manager.failed.retry(job_id)
                console.success(f"Job {job_id} was pushed back onto the queue.")
                return
            count = rt.manager.failed.count()
            if count == 0:
                console.info("No failed jobs.")
                return
            if not yes and not ask_confirmation(f"Retry all {count} failed job(s)?"):
                console.info("Aborted. Nothing was changed.")
                raise typer.Exit(EXIT_FAILURE)
            retried, errors = rt.manager.failed.retry_all()
        except FailedJobNotFoundError as exc:
            raise _fail(exc) from exc
        except QueueException as exc:
            raise _fail(exc) from exc
    console.success(f"{retried} failed job(s) pushed back onto the queue.")
    if errors:
        console.error(f"{errors} job(s) could not be retried and were left in the failed list.")
        raise typer.Exit(EXIT_FAILURE)


def queue_forget(
    job_id: str = typer.Argument(..., metavar="JOB_ID", help="Failed job id to delete."),
    yes: bool = YES,
) -> None:
    """Delete one failed job permanently (asks for confirmation)."""
    with exit_on_error(), open_runtime(get_settings()) as rt:
        try:
            record = rt.manager.failed.get(job_id)
            if not yes and not ask_confirmation(f"Permanently delete failed job {record.id} ({record.name})?"):
                console.info("Aborted. Nothing was changed.")
                raise typer.Exit(EXIT_FAILURE)
            rt.manager.failed.forget(job_id)
        except QueueException as exc:
            raise _fail(exc) from exc
    console.success(f"Failed job {job_id} deleted.")


def queue_flush(yes: bool = YES) -> None:
    """Delete ALL failed jobs permanently (DESTRUCTIVE; asks for confirmation)."""
    with exit_on_error(), open_runtime(get_settings()) as rt:
        try:
            count = rt.manager.failed.count()
            if count == 0:
                console.info("No failed jobs.")
                return
            console.warning(f"This permanently deletes ALL {count} failed job(s) and their payloads.")
            if not yes and not _typed("flush"):
                console.info("Aborted. Nothing was changed.")
                raise typer.Exit(EXIT_FAILURE)
            deleted = rt.manager.failed.flush()
        except QueueException as exc:
            raise _fail(exc) from exc
    console.success(f"{deleted} failed job(s) deleted.")


def _typed(word: str) -> bool:
    if not ask_confirmation("This is destructive. Do you want to continue?"):
        return False
    try:
        return typer.prompt(f"Type '{word}' to confirm", default="", show_default=False).strip() == word
    except typer.Abort:
        return False


def queue_check() -> None:
    """Check the queue configuration, backend connection and queue sizes (read-only)."""
    settings = get_settings()
    console.info("Queue Check")
    console.info()
    console.info(f"Enabled: {'yes' if settings.QUEUE_ENABLED else 'no'}")
    console.info(f"Driver: {settings.QUEUE_DRIVER}")
    console.info(f"Default queue: {settings.QUEUE_DEFAULT}")
    if settings.QUEUE_DRIVER == "redis":
        console.info(f"Redis: {settings.REDIS_HOST}:{settings.REDIS_PORT} (db {settings.REDIS_DB})")
    if not settings.QUEUE_ENABLED:
        console.info()
        console.info("Queue is disabled; nothing else to check.")
        return
    with exit_on_error(), open_runtime(settings) as rt:
        try:
            rt.manager.check()
            stats = rt.manager.stats()
            failed = rt.manager.failed.count()
        except QueueException as exc:
            console.info("Connection: Failed")
            raise _fail(exc) from exc
        jobs = rt.manager.registry.names()
    console.info("Connection: OK")
    console.info(
        f"Queue '{settings.QUEUE_DEFAULT}': ready={stats.ready} delayed={stats.delayed} reserved={stats.reserved}"
    )
    console.info(f"Failed jobs: {failed}")
    console.info(f"Registered jobs: {len(jobs)}")
    console.info()
    console.info("Overall Status: HEALTHY")


FAILED_SPEC = CommandSpec("queue:failed", queue_failed, "List failed jobs.")
RETRY_SPEC = CommandSpec("queue:retry", queue_retry, "Retry one failed job, or all of them.")
FORGET_SPEC = CommandSpec("queue:forget", queue_forget, "Delete one failed job (asks for confirmation).")
FLUSH_SPEC = CommandSpec("queue:flush", queue_flush, "DANGEROUS: delete ALL failed jobs.")
CHECK_SPEC = CommandSpec("queue:check", queue_check, "Check the queue driver, connection and sizes.")
