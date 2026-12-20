"""{{ class_name }}: a background job.

Register it (nothing is registered automatically) in ``{{ app_package }}/providers/queue.py``::

    from {{ app_package }}.jobs.{{ snake }} import {{ class_name }}

    class QueueServiceProvider(ServiceProvider):
        JOBS = ({{ class_name }},)

Dispatch it (``QUEUE_ENABLED=true`` and the queue tables migrated)::

    await queue.dispatch({{ class_name }}(...))                  # queue = container.resolve(QueueManager)
    await queue.dispatch({{ class_name }}(...), delay=60, queue="emails")

Run a worker: ``python manage.py queue:work``.

Rules: constructor parameters must be plain data (str, int, float, bool, None,
list, dict) stored as same-named public attributes; never pass sessions,
connections or secrets - pass an id and load things inside ``handle``.
Delivery is at-least-once, so ``handle`` must be safe to run twice.
"""

from fastapi_modular_framework.queue.job import Job


class {{ class_name }}(Job):
    """{{ human }} job."""

    # Optional options (defaults come from settings / worker flags):
    # queue = "default"
    # priority = 0              # 0-9, higher runs first
    # max_attempts = 3
    # timeout = 60              # seconds
    # retry_after = 10          # seconds before a retry
    # backoff = "exponential"   # or e.g. (10, 60, 300)

    def __init__(self, item_id: int) -> None:
        self.item_id = item_id  # TODO: replace with your own plain-data fields

    async def handle(self) -> None:
        """Do the work. May be ``def`` or ``async def``.

        Typed parameters are injected from the container, e.g.
        ``async def handle(self, session: Session) -> None`` (a fresh session per job).
        """
        # TODO: implement. Raise an exception to fail the attempt (it is retried per the options).

    # def failed(self, exception: BaseException) -> None:
    #     """Called once after the last failed attempt."""
