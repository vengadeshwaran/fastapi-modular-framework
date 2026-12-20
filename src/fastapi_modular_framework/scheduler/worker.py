"""The continuous scheduler worker behind ``schedule:work``.

Runs as its own process (never inside the FastAPI event loop): every
``poll_interval`` seconds it asks the runner for due tasks and lets them run in the
background, so a long task never delays the next poll. Sleeping uses an event, so a
stop request wakes it immediately (no busy loop, no waiting out the interval).

Shutdown: the first ``request_stop`` stops polling and **waits for running tasks**
(each bounded by its own timeout); a second one cancels them. Locks are released and
history is written for cancelled tasks.
"""

import asyncio
from dataclasses import dataclass
import logging
import time

from fastapi_modular_framework.scheduler.runner import RunOutcome, SchedulerRunner

logger = logging.getLogger(__name__)

HOUSEKEEPING_INTERVAL_SECONDS = 3600


@dataclass
class WorkerStats:
    ticks: int = 0
    started: int = 0
    failed: int = 0
    stop_reason: str = ""


class SchedulerWorker:
    def __init__(
        self,
        runner: SchedulerRunner,
        *,
        poll_interval: float = 15.0,
        once: bool = False,
        max_time: float | None = None,
    ) -> None:
        self.runner = runner
        self.poll_interval = poll_interval
        self.once = once
        self.max_time = max_time
        self.stats = WorkerStats()
        self._stop = asyncio.Event()
        self._force = False
        self._inflight: set[asyncio.Task[list[RunOutcome]]] = set()
        runner.on_unclean_timeout = self.request_stop

    @property
    def stopping(self) -> bool:
        return self._stop.is_set()

    def request_stop(self, reason: str = "stop requested") -> None:
        if self._stop.is_set():
            if not self._force:
                self._force = True
                logger.warning("Second stop request: cancelling running tasks.")
                for task in self._inflight:
                    task.cancel()
            return
        self.stats.stop_reason = self.stats.stop_reason or reason
        self._stop.set()

    async def run(self) -> WorkerStats:
        logger.info("Scheduler worker %s started (poll every %ss).", self.runner.worker_id, self.poll_interval)
        begun = time.monotonic()
        last_housekeeping = 0.0
        try:
            while not self._stop.is_set():
                try:
                    await self._tick()
                except Exception:  # noqa: BLE001 - one bad tick must not kill the worker
                    logger.exception("Scheduler tick failed; will try again.")
                if time.monotonic() - last_housekeeping >= HOUSEKEEPING_INTERVAL_SECONDS:
                    last_housekeeping = time.monotonic()
                    await self.runner.housekeeping()
                if self.once:
                    self.request_stop("one tick done (--once)")
                    break
                if self.max_time is not None and time.monotonic() - begun >= self.max_time:
                    self.request_stop("max time reached (--max-time)")
                    break
                await self._sleep()
        finally:
            await self._drain()
            self.stats.stop_reason = self.stats.stop_reason or "finished"
            logger.info("Scheduler worker %s stopped: %s", self.runner.worker_id, self.stats.stop_reason)
        return self.stats

    async def _tick(self) -> None:
        self.stats.ticks += 1
        for task in await self.runner.tick():
            self._inflight.add(task)
            task.add_done_callback(self._inflight.discard)
            task.add_done_callback(self._count)

    def _count(self, task: "asyncio.Task[list[RunOutcome]]") -> None:
        if task.cancelled() or task.exception() is not None:
            return
        for outcome in task.result():
            self.stats.started += 1
            self.stats.failed += int(outcome.failed)

    async def _sleep(self) -> None:
        try:
            await asyncio.wait_for(self._stop.wait(), self.poll_interval)
        except asyncio.TimeoutError:
            pass

    async def _drain(self) -> None:
        if not self._inflight:
            return
        logger.info("Waiting for %d running task(s) to finish.", len(self._inflight))
        await asyncio.gather(*list(self._inflight), return_exceptions=True)
