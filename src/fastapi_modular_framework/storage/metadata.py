"""Plain data returned by storage operations."""

from dataclasses import dataclass
from datetime import datetime

from fastapi_modular_framework.storage.visibility import Visibility


@dataclass(frozen=True)
class FileMetadata:
    path: str
    size: int
    mime_type: str
    last_modified: datetime | None  # UTC
    visibility: Visibility


@dataclass(frozen=True)
class StoredFile:
    """Result of ``StorageManager.store()``: where an upload ended up."""

    disk: str
    path: str
    original_name: str  # sanitised; for display only, never used as a path
    size: int
    mime_type: str
