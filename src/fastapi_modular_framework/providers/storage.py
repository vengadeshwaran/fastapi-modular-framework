"""Storage provider: one StorageManager per application, only when enabled.

With ``STORAGE_ENABLED=false`` (default) it does nothing: no storage module, boto3 or driver is
imported and no directory is touched. When enabled:

* ``register()`` binds :class:`StorageManager` as a lazy per-application singleton. Disks are built
  on first use - no filesystem access or network connection happens at startup;
* ``boot()`` registers the optional ``DeleteStoredFileJob`` when the queue is enabled;
* ``shutdown()`` closes every disk that was opened.

Add custom disks by editing ``DISKS`` (a ``name -> (settings, signer) -> StorageDriver`` mapping).
Tests can replace a disk: ``manager.swap_disk("local", MemoryDriver())``.
"""

import logging
from typing import Any, ClassVar, cast

from fastapi_modular_framework.core.config import Settings
from fastapi_modular_framework.framework.provider import ServiceProvider

logger = logging.getLogger(__name__)


class StorageServiceProvider(ServiceProvider):
    #: Extra disks: ``{"archive": lambda settings, signer: MyDriver(...)}``.
    DISKS: ClassVar[dict[str, Any]] = {}

    _manager: Any = None

    @property
    def _settings(self) -> Settings:
        return cast(Settings, self.settings)

    def register(self) -> None:
        if not self._settings.STORAGE_ENABLED:
            return
        from fastapi_modular_framework.storage.manager import StorageManager  # lazy: only when enabled

        self.container.singleton(StorageManager, lambda r: self._build())

    def boot(self) -> None:
        settings = self._settings
        if not settings.STORAGE_ENABLED:
            return
        from fastapi_modular_framework.storage.manager import StorageManager

        manager = self.container.resolve(StorageManager)
        if settings.QUEUE_ENABLED:
            from fastapi_modular_framework.queue.manager import QueueManager
            from fastapi_modular_framework.storage.jobs import register_job

            register_job(self.container.resolve(QueueManager))
        logger.info("Storage enabled (disks: %s; default: %s)", ", ".join(manager.disks()), manager.default_disk)

    def shutdown(self) -> None:
        manager, self._manager = self._manager, None
        if manager is not None:
            manager.close()

    def _build(self) -> Any:
        from fastapi_modular_framework.storage.factory import create_manager

        self._manager = create_manager(self._settings, disks=self.DISKS)
        return self._manager
