"""Queue worker.

Lifecycle of one job (``Worker.run_next``)
------------------------------------------
1. **reserve** - the driver atomically takes the next ready job (``attempts`` += 1);
   it is invisible to other workers until it completes, is released, or its
   reservation (``timeout`` + 30 s grace) expires because this worker died.
2. **guards** - an unknown job name, a corrupt payload, or a job already at its
   attempt limit (e.g. it keeps crashing workers) is failed permanently without
   running: it can never loop forever.
3. **build** - the job is rebuilt from its payload (trusted registry only) and
   its ``handle`` parameters are injected from the application container inside a
   fresh scope (e.g. its own database ``Session``), closed when the job ends.
4. **run** - sync handlers run in a daemon thread, async ones are awaited, both
   under ``timeout`` (job option > ``--timeout`` > ``QUEUE_JOB_TIMEOUT``).
5. **outcome**
   * success -> ``complete`` (deleted);
   * exception/timeout and attempts left -> ``release`` with the retry delay
     (see :mod:`fastapi_modular_framework.queue.retry`);
   * exception/timeout and no attempts left -> ``fail`` (stored in failed jobs with
     the exception class and a sanitized message, then ``Job.failed()`` is called);
   * cancellation (hard shutdown) -> ``release`` immediately so no work is lost.

Shutdown: ``request_stop()`` (SIGTERM/SIGINT in the CLI) lets the current job
finish, then ``run`` returns. A **sync** handler that exceeds its timeout cannot be
killed (Python threads are not interruptible): the attempt is recorded as failed
and the worker stops so a supervisor restarts a clean process; the stray thread
is a daemon and dies with it. Async handlers are truly cancelled.

The worker owns no global state; it only uses the manager and container it is
given. Job payloads are never logged.
"""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
import inspect
import logging
import os
import time
from typing import Any
import uuid

from fastapi_modular_framework.framework.autowire import UnresolvableParameterError, resolve_arguments
from fastapi_modular_framework.framework.container import Container
from fastapi_modular_framework.framework.threads import run_in_daemon_thread
from fastapi_modular_framework.queue.contracts import JobRecord, after, utcnow
from fastapi_modular_framework.queue.exceptions import (
    JobPayloadError,
    JobTimeoutError,
    QueueException,
    UnknownJobError,
)
from fastapi_modular_framework.queue.failed import failure_for
from fastapi_modular_framework.queue.job import Job, JobOptions
from fastapi_modular_framework.queue.manager import QueueManager
from fastapi_modular_framework.queue.retry import RetryPolicy
from fastapi_modular_framework.queue.serializers import decode_envelope

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT = 60


class MaxAttemptsExceededError(QueueException):
    default_message = "The job exceeded its maximum attempts without finishing (worker crashes?)."


@dataclass
class WorkerStats:
    processed: int = 0
    succeeded: int = 0
    retried: int = 0
    failed: int = 0
    stop_reason: str = ""
    started_at: float = field(default_factory=time.monotonic)


class Worker:
    def __init__(
        self,
        manager: QueueManager,
        container: Container,
        *,
        queues: list[str] | None = None,
        sleep: float = 3.0,
        tries: int | None = None,
        timeout: int | None = None,
        max_jobs: int | None = None,
        max_time: float | None = None,
        once: bool = False,
        clock: Callable[[], datetime] = utcnow,
        worker_id: str | None = None,
    ) -> None:
        self.manager = manager
        self.container = container
        self.queues = queues or [manager.default_queue]
        self.sleep = sleep
        self.timeout = timeout
        self.max_jobs = max_jobs
        self.max_time = max_time
        self.once = once
        self._clock = clock
        self.worker_id = worker_id or f"{os.getpid()}-{uuid.uuid4().hex[:8]}"
        base = manager.retry
        self.retry = RetryPolicy(tries or base.default_max_attempts, base.default_retry_after)
        self.stats = WorkerStats()
        self._stop_requested = False
        self._stop_event: asyncio.Event | None = None

    # -- control ---------------------------------------------------------------------
    def request_stop(self, reason: str = "stop requested") -> None:
        """Finish the current job, then leave :meth:`run`. Safe from signal handlers."""
        if not self._stop_requested:
            self._stop_requested = True
            self.stats.stop_reason = self.stats.stop_reason or reason
        if self._stop_event is not None:
            self._stop_event.set()

    @property
    def stopping(self) -> bool:
        return self._stop_requested

    async def run(self) -> WorkerStats:
        """Process jobs until a stop condition is met; returns the statistics."""
        self._stop_event = asyncio.Event()
        if self._stop_requested:
            self._stop_event.set()
        self.stats.started_at = time.monotonic()
        logger.info("Worker %s started on queue(s) %s", self.worker_id, ",".join(self.queues))
        try:
            while not self._stop_requested:
                if self.max_jobs is not None and self.stats.processed >= self.max_jobs:
                    self.request_stop(f"processed {self.stats.processed} job(s) (--max-jobs)")
                    break
                if self.max_time is not None and time.monotonic() - self.stats.started_at >= self.max_time:
                    self.request_stop("maximum run time reached (--max-time)")
                    break
                if await self.run_next():
                    if self.once:
                        self.request_stop("processed one job (--once)")
                    continue
                if self.once:
                    self.request_stop("no job available (--once)")
                    break
                await self._sleep()
        finally:
            self.stats.stop_reason = self.stats.stop_reason or "finished"
            logger.info("Worker %s stopped: %s", self.worker_id, self.stats.stop_reason)
        return self.stats

    async def _sleep(self) -> None:
        assert self._stop_event is not None
        try:  # wakes immediately when a stop is requested; never a busy loop
            await asyncio.wait_for(self._stop_event.wait(), timeout=self.sleep)
        except asyncio.TimeoutError:
            pass

    # -- one job ---------------------------------------------------------------------------
    async def run_next(self) -> bool:
        """Reserve and process one job; returns False when nothing was ready."""
        record = await asyncio.to_thread(
            self.manager.driver.reserve, self.queues,
            worker_id=self.worker_id, min_lease=self.timeout or 0,
        )
        if record is None:
            return False
        try:
            await self._process(record)
        except asyncio.CancelledError:
            # Hard shutdown mid-job: hand the job straight back so no work is lost.
            await asyncio.shield(asyncio.to_thread(self._release, record, 0))
            raise
        self.stats.processed += 1
        return True

    def _options(self, job: Job | None) -> JobOptions:
        return job.options() if job is not None else JobOptions()

    async def _process(self, record: JobRecord) -> None:
        log = {"job": record.id, "name": record.name, "queue": record.queue, "attempt": record.attempts}
        job: Job | None = None
        try:
            envelope = decode_envelope(record.payload)
            job_class = self.manager.registry.get(envelope.name)  # trusted classes only
            job = job_class.from_payload(envelope.data)
        except (UnknownJobError, JobPayloadError) as exc:
            logger.error("Job %(job)s (%(name)s) cannot run: %(why)s", {**log, "why": type(exc).__name__})
            await self._fail(record, job, exc, call_hook=False)  # retrying cannot help
            return

        options = job.options()
        limit = self.retry.max_attempts(options)
        if record.attempts > limit:
            await self._fail(record, job, MaxAttemptsExceededError(), call_hook=True)
            return

        job._job_id, job._attempt = record.id, record.attempts
        timeout = options.timeout or self.timeout or self.manager.default_timeout or DEFAULT_TIMEOUT
        logger.info("Processing job %(job)s (%(name)s) on %(queue)s, attempt %(attempt)d", log)
        started = time.monotonic()
        try:
            await self._execute(job, timeout)
        except Exception as exc:
            logger.error(
                "Job %s (%s) attempt %d failed after %.2fs: %s",
                record.id, record.name, record.attempts, time.monotonic() - started, type(exc).__name__,
                exc_info=True,
            )
            if isinstance(exc, JobTimeoutError) and not inspect.iscoroutinefunction(job.handle):
                self.request_stop("a sync job timed out; restart the worker (its thread cannot be killed)")
            if self.retry.should_retry(options, record.attempts):
                delay = self.retry.delay(options, record.attempts)
                await asyncio.to_thread(self._release, record, delay)
                self.stats.retried += 1
                logger.warning("Job %s will be retried in %ds (attempt %d of %d)", record.id, delay, record.attempts, limit)
            else:
                await self._fail(record, job, exc, call_hook=True)
            return
        await asyncio.to_thread(self.manager.driver.complete, record.id)
        self.stats.succeeded += 1
        logger.info("Processed job %s (%s) in %.2fs", record.id, record.name, time.monotonic() - started)

    async def _execute(self, job: Job, timeout: int) -> None:
        with self.container.create_scope() as scope:  # per-job scope: sessions etc. are never shared
            try:
                kwargs = resolve_arguments(job.handle, self.container, scope)
            except UnresolvableParameterError as exc:
                raise JobPayloadError(
                    f"Cannot run {type(job).__name__}: no binding for handle() parameter '{exc.parameter}'."
                ) from exc
            try:
                if inspect.iscoroutinefunction(job.handle):
                    await asyncio.wait_for(job.handle(**kwargs), timeout)
                else:
                    await asyncio.wait_for(run_in_daemon_thread(lambda: job.handle(**kwargs)), timeout)
            except asyncio.TimeoutError:
                raise JobTimeoutError(f"The job exceeded its timeout of {timeout} seconds.") from None

    def _release(self, record: JobRecord, delay: float) -> None:
        self.manager.driver.release(record.id, available_at=after(delay, self._clock()))

    async def _fail(self, record: JobRecord, job: Job | None, exc: BaseException, *, call_hook: bool) -> None:
        await asyncio.to_thread(self.manager.driver.fail, record.id, failure_for(record, exc))
        self.stats.failed += 1
        logger.error("Job %s (%s) failed permanently: %s", record.id, record.name, type(exc).__name__)
        if call_hook and job is not None:
            try:
                result = job.failed(exc)
                if inspect.isawaitable(result):
                    await result
            except Exception:  # noqa: BLE001 - a broken hook must not stop the worker
                logger.exception("Job %s failed() hook raised", record.id)
