"""Optional queue integration: deferred deletion (and the pattern for other background file work).

Jobs carry only plain data - a disk name and a path - never file objects, handles or content.
Storage never needs the queue; this is registered only when ``QUEUE_ENABLED=true``.

    await queue.dispatch(DeleteStoredFileJob("public", "avatars/old.png"), delay=3600)
"""

from fastapi_modular_framework.queue.exceptions import DuplicateJobError
from fastapi_modular_framework.queue.job import Job
from fastapi_modular_framework.queue.manager import QueueManager
from fastapi_modular_framework.storage.manager import StorageManager


class DeleteStoredFileJob(Job):
    job_name = "storage.delete_file"

    def __init__(self, disk: str, path: str) -> None:
        self.disk = disk
        self.path = path

    def handle(self, storage: StorageManager) -> None:
        storage.disk(self.disk).delete(self.path)  # idempotent: safe under at-least-once delivery


def register_job(queue: QueueManager) -> None:
    try:
        queue.register(DeleteStoredFileJob)
    except DuplicateJobError:
        pass
