"""ORM models for the database queue driver (tables created by migration 0005)."""

from fastapi_modular_framework.queue.models.failed_job import FailedJob
from fastapi_modular_framework.queue.models.queued_job import QueuedJob

__all__ = ["FailedJob", "QueuedJob"]
