"""Retry policy: how many attempts, and how long to wait between them.

* ``max_attempts``: job option > worker ``--tries`` > ``QUEUE_MAX_ATTEMPTS``.
  The attempt counter increases every time a worker *reserves* the job, so a
  worker crash also consumes an attempt (no infinite crash loops).
* delay before attempt ``n + 1`` after attempt ``n`` fails:
  * no ``backoff``: ``retry_after`` (job option > ``QUEUE_RETRY_AFTER``);
  * ``backoff = "exponential"``: ``retry_after * 2 ** (n - 1)``, capped at 1 hour;
  * ``backoff = (5, 30, 120)``: the n-th value (the last one repeats).
"""

from dataclasses import dataclass

from fastapi_modular_framework.queue.job import MAX_BACKOFF_SECONDS, JobOptions


@dataclass(frozen=True)
class RetryPolicy:
    default_max_attempts: int = 3
    default_retry_after: int = 90

    def max_attempts(self, options: JobOptions) -> int:
        return options.max_attempts if options.max_attempts is not None else self.default_max_attempts

    def should_retry(self, options: JobOptions, attempts_made: int) -> bool:
        return attempts_made < self.max_attempts(options)

    def delay(self, options: JobOptions, attempts_made: int) -> int:
        """Seconds to wait after the ``attempts_made``-th failed attempt."""
        base = options.retry_after if options.retry_after is not None else self.default_retry_after
        backoff = options.backoff
        if backoff is None:
            return base
        if backoff == "exponential":
            return min(base * 2 ** max(attempts_made - 1, 0), MAX_BACKOFF_SECONDS)
        assert isinstance(backoff, tuple)
        return backoff[min(max(attempts_made - 1, 0), len(backoff) - 1)]
