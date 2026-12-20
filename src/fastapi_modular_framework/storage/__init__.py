"""File storage (optional; off unless ``STORAGE_ENABLED=true``). Imports are lazy, so importing
``fastapi_modular_framework.storage`` never loads boto3 or any driver::

    from fastapi_modular_framework.storage import StorageManager
"""

from typing import Any

__all__ = ["FileValidator", "StorageDriver", "StorageManager", "StoredFile", "ValidationPolicy", "Visibility"]

_EXPORTS = {
    "StorageManager": "fastapi_modular_framework.storage.manager",
    "StorageDriver": "fastapi_modular_framework.storage.contracts.storage_driver",
    "FileValidator": "fastapi_modular_framework.storage.validation.file_validator",
    "ValidationPolicy": "fastapi_modular_framework.storage.validation.file_validator",
    "StoredFile": "fastapi_modular_framework.storage.metadata",
    "Visibility": "fastapi_modular_framework.storage.visibility",
}


def __getattr__(name: str) -> Any:
    module = _EXPORTS.get(name)
    if module is None:
        raise AttributeError(f"module 'fastapi_modular_framework.storage' has no attribute {name!r}")
    import importlib

    return getattr(importlib.import_module(module), name)
