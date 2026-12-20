"""Job base class.

A job is a small class whose constructor takes plain data and whose
``handle`` does the work::

    class SendWelcomeEmail(Job):
        queue = "emails"          # optional options, see below
        max_attempts = 5

        def __init__(self, email: str) -> None:
            self.email = email    # constructor params are stored as same-named attributes

        async def handle(self, mailer: Mailer) -> None:   # sync or async; typed params are injected
            await mailer.send_welcome(self.email)

* **Payload** - the public instance attributes (``vars(self)``) are the payload
  (see :mod:`fastapi_modular_framework.queue.serializers` for supported types). Override
  ``to_payload`` / ``from_payload`` for anything else.
* **Injection** - ``handle`` parameters are resolved from the application
  container by type annotation, in a fresh scope per job (e.g. a database
  ``Session`` that is closed when the job ends).
* **Options** (class attributes, all optional - defaults come from settings /
  worker flags): ``queue``, ``priority`` (0-9, higher first), ``max_attempts``,
  ``timeout`` seconds, ``retry_after`` seconds before a retry, ``backoff``
  (``"exponential"`` or a tuple of per-attempt delays).
* ``failed(exception)`` is an optional hook called once when the job has
  permanently failed.

Jobs must be **registered** (``QueueServiceProvider.JOBS``) before they can be
dispatched or run; delivery is at-least-once, so ``handle`` must be idempotent.
"""

from dataclasses import dataclass
from typing import Any, ClassVar

from fastapi_modular_framework.queue.exceptions import InvalidJobError, InvalidQueueArgumentError
from fastapi_modular_framework.queue.serializers import extract_payload, rebuild

MAX_PRIORITY = 9
MAX_BACKOFF_SECONDS = 3600
Backoff = tuple[int, ...] | str | None


@dataclass(frozen=True)
class JobOptions:
    """Resolved per-job options (``None`` = fall back to the default)."""

    queue: str | None = None
    priority: int = 0
    max_attempts: int | None = None
    timeout: int | None = None
    retry_after: int | None = None
    backoff: Backoff = None


class Job:
    """Base class for queued jobs."""

    job_name: ClassVar[str | None] = None
    queue: ClassVar[str | None] = None
    priority: ClassVar[int] = 0
    max_attempts: ClassVar[int | None] = None
    timeout: ClassVar[int | None] = None
    retry_after: ClassVar[int | None] = None
    backoff: ClassVar[Backoff] = None

    # Set by the worker while the job runs (not part of the payload).
    _job_id: str | None = None
    _attempt: int = 0

    def handle(self) -> Any:  # pragma: no cover - overridden
        raise NotImplementedError(f"{type(self).__name__} must implement handle().")

    def failed(self, exception: BaseException) -> Any:  # noqa: B027 - optional hook
        """Called once after the final failed attempt (sync or async)."""

    # -- identification ------------------------------------------------------------
    @property
    def job_id(self) -> str | None:
        """Queue id of this run (``None`` outside a worker)."""
        return self._job_id

    @property
    def attempt(self) -> int:
        """1-based attempt number of this run (0 outside a worker)."""
        return self._attempt

    @classmethod
    def resolved_name(cls) -> str:
        return cls.job_name or f"{cls.__module__}.{cls.__qualname__}"

    # -- payload -------------------------------------------------------------------------
    def to_payload(self) -> dict[str, Any]:
        return extract_payload(self)

    @classmethod
    def from_payload(cls, data: dict[str, Any]) -> "Job":
        return rebuild(cls, data)  # type: ignore[no-any-return]

    # -- options ---------------------------------------------------------------------------
    @classmethod
    def class_options(cls) -> JobOptions:
        return JobOptions(cls.queue, cls.priority, cls.max_attempts, cls.timeout, cls.retry_after, cls.backoff)

    def options(self) -> JobOptions:
        """Options for this instance (override to compute them per instance)."""
        return type(self).class_options()


def validate_queue_name(name: object) -> str:
    import re

    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_.\-]{1,64}", name):
        raise InvalidQueueArgumentError(
            "Queue names are 1-64 characters of letters, digits, '_', '-' or '.'."
        )
    return name


def validate_options(options: JobOptions, owner: str) -> JobOptions:
    """Raise :class:`InvalidJobError` for unusable options."""

    def bad(what: str) -> InvalidJobError:
        return InvalidJobError(f"{owner}: {what}")

    if options.queue is not None:
        try:
            validate_queue_name(options.queue)
        except InvalidQueueArgumentError as exc:
            raise bad("invalid queue name.") from exc
    if isinstance(options.priority, bool) or not isinstance(options.priority, int) \
            or not 0 <= options.priority <= MAX_PRIORITY:
        raise bad(f"priority must be an integer 0-{MAX_PRIORITY}.")
    for label, value, minimum in (
        ("max_attempts", options.max_attempts, 1),
        ("timeout", options.timeout, 1),
        ("retry_after", options.retry_after, 0),
    ):
        if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value < minimum):
            raise bad(f"{label} must be an integer >= {minimum}.")
    backoff = options.backoff
    if backoff is not None and backoff != "exponential":
        if not (
            isinstance(backoff, tuple) and backoff
            and all(isinstance(d, int) and not isinstance(d, bool) and d >= 0 for d in backoff)
        ):
            raise bad("backoff must be 'exponential' or a non-empty tuple of delays in seconds.")
    return options
