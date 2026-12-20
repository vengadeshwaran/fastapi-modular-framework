"""FakeStorage: a real :class:`StorageManager` whose disks are in-memory drivers.

No filesystem, no S3, no AWS credentials. Disks follow the production :class:`StorageDriver` contract
(path normalisation, overwrite rules, size limits, visibility/URL rules) because they are the framework's own
``MemoryDriver``; this module only adds failure simulation and assertions.

    storage = FakeStorage()                          # disks: "local" (private, default) and "public"
    storage.put("documents/report.pdf", b"%PDF-1.4")
    storage.assert_exists("documents/report.pdf")
    storage.assert_missing("documents/unknown.pdf")
    storage.fail("put", disk="public")               # next uploads to "public" raise StorageIOError
"""

from collections.abc import Iterable

from fastapi_modular_framework.storage.drivers.memory import MemoryDriver
from fastapi_modular_framework.storage.exceptions import StorageException, StorageIOError, StorageFileNotFoundError
from fastapi_modular_framework.storage.manager import StorageManager
from fastapi_modular_framework.storage.metadata import FileMetadata
from fastapi_modular_framework.storage.paths import normalize_path
from fastapi_modular_framework.storage.visibility import Visibility
from fastapi_modular_framework.testing.exceptions import FakeAssertionError

_OPERATIONS = frozenset({
    "put", "get", "open", "stream", "delete", "exists", "size", "mime_type", "metadata", "files", "directories",
    "create_directory", "delete_directory", "url", "temporary_url", "copy", "move",
})


class FaultyMemoryDriver(MemoryDriver):
    """``MemoryDriver`` that can fail named operations and hide files (to simulate missing data)."""

    def __init__(self, **kwargs: object) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self._faults: dict[str, StorageException] = {}
        self._hidden: set[str] = set()

    def __getattribute__(self, name: str):  # type: ignore[no-untyped-def]
        if name in _OPERATIONS:
            faults = object.__getattribute__(self, "_faults")
            error = faults.get(name) or faults.get("*")
            if error is not None:
                raise error
        return super().__getattribute__(name)

    def fail(self, operation: str, error: StorageException | None = None) -> None:
        if operation != "*" and operation not in _OPERATIONS:
            raise ValueError(f"Unknown storage operation {operation!r}.")
        self._faults[operation] = error or StorageIOError()

    def heal(self, operation: str | None = None) -> None:
        if operation is None:
            self._faults.clear()
        else:
            self._faults.pop(operation, None)

    def hide(self, path: str) -> None:
        self._hidden.add(normalize_path(path))

    def exists(self, path: str) -> bool:
        return normalize_path(path) not in self._hidden and super().exists(path)

    def get(self, path: str) -> bytes:
        if normalize_path(path) in self._hidden:
            raise StorageFileNotFoundError()
        return super().get(path)


class FakeStorage(StorageManager):
    def __init__(self, disks: Iterable[str] = ("local", "public"), *, default_disk: str = "local", public: Iterable[str] = ("public",)) -> None:
        super().__init__(default_disk)
        public_set = set(public)
        self._drivers: dict[str, FaultyMemoryDriver] = {}
        for name in disks:
            driver = FaultyMemoryDriver(
                name=name, visibility=Visibility.PUBLIC if name in public_set else Visibility.PRIVATE, url_base=f"/fake-storage/{name}"
            )
            self._drivers[name] = driver
            self.swap_disk(name, driver)

    def faulty(self, disk: str | None = None) -> FaultyMemoryDriver:
        return self._drivers[disk or self.default_disk]

    # -- simulation ---------------------------------------------------------------------------------------
    def fail(self, operation: str = "*", *, disk: str | None = None, error: StorageException | None = None) -> None:
        """Make ``operation`` (or ``"*"`` for all) raise on ``disk`` until :meth:`heal`."""
        self.faulty(disk).fail(operation, error)

    def heal(self, *, disk: str | None = None) -> None:
        for name in ([disk] if disk else list(self._drivers)):
            self._drivers[name].heal()

    def simulate_missing(self, path: str, *, disk: str | None = None) -> None:
        """Pretend ``path`` does not exist even if it was stored."""
        self.faulty(disk).hide(path)

    # -- inspection ----------------------------------------------------------------------------------------
    def all_files(self, disk: str | None = None) -> list[str]:
        return self.disk(disk).files("", recursive=True)

    def visibility_of(self, path: str, *, disk: str | None = None) -> Visibility:
        return self.metadata(path, disk=disk).visibility

    def contents(self, path: str, *, disk: str | None = None) -> bytes:
        return self.get(path, disk=disk)

    def describe(self, path: str, *, disk: str | None = None) -> FileMetadata:
        return self.metadata(path, disk=disk)

    # -- assertions -------------------------------------------------------------------------------------------
    def assert_exists(self, path: str, *, disk: str | None = None) -> None:
        if not self.exists(path, disk=disk):
            raise FakeAssertionError(f"Expected {path!r} to exist on disk {disk or self.default_disk!r}; files: {self.all_files(disk)}")

    def assert_missing(self, path: str, *, disk: str | None = None) -> None:
        if self.exists(path, disk=disk):
            raise FakeAssertionError(f"Expected {path!r} to be missing on disk {disk or self.default_disk!r}")

    def assert_contents(self, path: str, expected: bytes, *, disk: str | None = None) -> None:
        self.assert_exists(path, disk=disk)
        actual = self.get(path, disk=disk)
        if actual != expected:
            raise FakeAssertionError(f"{path!r} holds {len(actual)} byte(s) that differ from the expected {len(expected)} byte(s)")

    def assert_visibility(self, path: str, expected: Visibility, *, disk: str | None = None) -> None:
        actual = self.visibility_of(path, disk=disk)
        if actual is not expected:
            raise FakeAssertionError(f"{path!r} is {actual.value}, expected {expected.value}")

    def assert_empty(self, *, disk: str | None = None) -> None:
        files = self.all_files(disk)
        if files:
            raise FakeAssertionError(f"Expected disk {disk or self.default_disk!r} to be empty; files: {files}")

    def clear(self) -> None:
        """Delete every stored file on every disk and heal all simulated failures."""
        for driver in self._drivers.values():
            driver.heal()
            driver._hidden.clear()  # noqa: SLF001
            driver._files.clear()  # noqa: SLF001
            driver._dirs.clear()  # noqa: SLF001
