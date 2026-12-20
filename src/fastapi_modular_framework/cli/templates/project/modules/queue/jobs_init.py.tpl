"""Define this project's jobs and list them in ``JOBS`` (only registered jobs can be dispatched or run).

A job's constructor takes plain, JSON-safe data and stores it in same-named public attributes (they are the
payload); ``handle`` does the work and may declare typed parameters that the framework injects::

    from fastapi_modular_framework.queue.job import Job


    class GenerateReport(Job):
        queue = "reports"
        max_attempts = 3

        def __init__(self, report_id: int) -> None:
            self.report_id = report_id

        async def handle(self) -> None:      # delivery is at-least-once: make this idempotent
            ...


    JOBS = (GenerateReport,)
"""

#: Trusted job classes of this project (passed to the framework's ``QueueServiceProvider.JOBS``).
JOBS: tuple[type, ...] = ()
