"""Failed-job management (on top of any driver)."""

from collections.abc import Callable

from fastapi_modular_framework.framework.sanitize import MAX_MESSAGE_LENGTH, sanitize_message  # noqa: F401 - re-exported
from fastapi_modular_framework.queue.contracts import FailedRecord, JobRecord, QueueDriver, after, utcnow
from fastapi_modular_framework.queue.exceptions import FailedJobNotFoundError, QueueException

def failure_for(record: JobRecord, exc: BaseException) -> FailedRecord:
    """Build the stored failure: class name + sanitized message, never a traceback."""
    return FailedRecord(
        id=record.id,
        queue=record.queue,
        name=record.name,
        payload=record.payload,
        attempts=record.attempts,
        exception_class=type(exc).__name__,
        error_message=sanitize_message(str(exc)),
        failed_at=utcnow(),
    )


class FailedJobManager:
    """List, retry, forget and flush permanently failed jobs."""

    def __init__(self, driver: QueueDriver, clock: Callable = utcnow) -> None:
        self._driver = driver
        self._clock = clock

    def all(self, limit: int = 100) -> list[FailedRecord]:
        return self._driver.failed(limit)

    def count(self) -> int:
        return self._driver.count_failed()

    def get(self, job_id: str) -> FailedRecord:
        record = self._driver.get_failed(job_id)
        if record is None:
            raise FailedJobNotFoundError()
        return record

    def retry(self, job_id: str) -> None:
        """Put one failed job back on its queue (attempts reset)."""
        if not self._driver.requeue_failed(job_id, available_at=after(0, self._clock())):
            raise FailedJobNotFoundError()

    def retry_all(self) -> tuple[int, int]:
        """Retry every failed job; returns ``(retried, errors)`` - one bad job never stops the rest."""
        retried = errors = 0
        for record in self._driver.failed(limit=10_000):
            try:
                self.retry(record.id)
                retried += 1
            except FailedJobNotFoundError:
                continue  # removed concurrently
            except QueueException:
                errors += 1
        return retried, errors

    def forget(self, job_id: str) -> None:
        if not self._driver.forget_failed(job_id):
            raise FailedJobNotFoundError()

    def flush(self) -> int:
        return self._driver.flush_failed()
