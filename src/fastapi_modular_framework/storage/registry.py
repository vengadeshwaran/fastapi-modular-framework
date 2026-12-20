"""Disk registry: disk name -> lazily created driver. One registry per StorageManager (no module state)."""

from collections.abc import Callable
import re
import threading

from fastapi_modular_framework.storage.contracts.storage_driver import StorageDriver
from fastapi_modular_framework.storage.exceptions import DuplicateDiskError, StorageConfigurationError, UnknownDiskError

DiskFactory = Callable[[], StorageDriver]
_NAME = re.compile(r"[a-z][a-z0-9_\-]{0,31}")


def validate_disk_name(name: object) -> str:
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise StorageConfigurationError("A disk name is 1-32 lowercase letters, digits, '_' or '-', starting with a letter.")
    return name


class DiskRegistry:
    def __init__(self) -> None:
        self._factories: dict[str, DiskFactory] = {}
        self._drivers: dict[str, StorageDriver] = {}
        self._lock = threading.RLock()

    def register(self, name: str, factory: DiskFactory, *, replace: bool = False) -> None:
        validate_disk_name(name)
        with self._lock:
            if name in self._factories and not replace:
                raise DuplicateDiskError()
            self._factories[name] = factory
            old = self._drivers.pop(name, None)
        if old is not None:
            old.close()

    def swap(self, name: str, driver: StorageDriver) -> None:
        """Replace a disk with a ready driver (tests: ``swap('local', MemoryDriver())``)."""
        self.register(name, lambda: driver, replace=True)

    def has(self, name: str) -> bool:
        return name in self._factories

    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._factories))

    def get(self, name: str) -> StorageDriver:
        with self._lock:
            driver = self._drivers.get(name)
            if driver is None:
                factory = self._factories.get(name)
                if factory is None:
                    raise UnknownDiskError(f"The storage disk '{name}' is not configured (available: {', '.join(self.names()) or 'none'}).")
                driver = factory()
                self._drivers[name] = driver
            return driver

    def built(self) -> list[StorageDriver]:
        with self._lock:
            return list(self._drivers.values())

    def close(self) -> None:
        with self._lock:
            drivers, self._drivers = list(self._drivers.values()), {}
        for driver in reversed(drivers):
            try:
                driver.close()
            except Exception:  # noqa: BLE001, S110 - shutdown must close every disk
                pass
