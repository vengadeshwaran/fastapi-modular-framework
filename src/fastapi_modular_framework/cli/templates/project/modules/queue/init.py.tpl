"""Access to the framework's queue manager from this project's routes. Jobs live in ``jobs/``; the queue,
its drivers, the worker and retries are the framework's.

    from {{ package }}.modules.queue import Queue

    @router.post("/reports")
    async def start_report(queue: Queue):
        job_id = await queue.dispatch(GenerateReport(report_id=1))
"""

from typing import Annotated

from fastapi import Depends

from fastapi_modular_framework.framework.integration import inject
from fastapi_modular_framework.queue.manager import QueueManager

#: The application's queue manager (resolved from the framework container).
Queue = Annotated[QueueManager, Depends(inject(QueueManager))]
