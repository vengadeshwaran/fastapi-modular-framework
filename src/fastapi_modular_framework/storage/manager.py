"""The StorageManager: named disks behind one small API.

    storage = container.resolve(StorageManager)
    storage.put("documents/report.pdf", data)          # default disk
    storage.disk("public").url("avatars/a.png")        # a named disk
    saved = storage.store("avatars", upload, disk="public")   # validated upload with a generated name

Application code talks to this class and the :class:`StorageDriver` contract only.
"""

from typing import Any, BinaryIO
from collections.abc import Iterator

from fastapi_modular_framework.storage.contracts.storage_driver import DEFAULT_TEMPORARY_URL_TTL, StorageDriver
from fastapi_modular_framework.storage.exceptions import StorageConfigurationError
from fastapi_modular_framework.storage.metadata import FileMetadata, StoredFile
from fastapi_modular_framework.storage.paths import normalize_path
from fastapi_modular_framework.storage.registry import DiskFactory, DiskRegistry
from fastapi_modular_framework.storage.signing import UrlSigner
from fastapi_modular_framework.storage.validation.file_validator import FileValidator, ValidatedFile, generate_filename, safe_filename


class StorageManager:
    def __init__(
        self,
        default_disk: str,
        *,
        validator: FileValidator | None = None,
        signer: UrlSigner | None = None,
        registry: DiskRegistry | None = None,
    ) -> None:
        self.registry = registry or DiskRegistry()
        self.default_disk = default_disk
        self.validator = validator or FileValidator()
        self.signer = signer

    # -- disks --------------------------------------------------------------------------------
    def disk(self, name: str | None = None) -> StorageDriver:
        return self.registry.get(name or self.default_disk)

    def register_disk(self, name: str, factory: DiskFactory, *, replace: bool = False) -> None:
        self.registry.register(name, factory, replace=replace)

    def swap_disk(self, name: str, driver: StorageDriver) -> None:
        """Replace a disk with another driver, e.g. an in-memory one in tests."""
        self.registry.swap(name, driver)

    def disks(self) -> tuple[str, ...]:
        return self.registry.names()

    def check(self, *, connect: bool = False) -> list[tuple[str, bool, str]]:
        """``[(disk, ok, message)]`` for every disk. Never raises; messages are safe to print."""
        out: list[tuple[str, bool, str]] = []
        for name in self.disks():
            try:
                self.disk(name).check(connect=connect)
                out.append((name, True, "OK"))
            except Exception as exc:  # noqa: BLE001
                out.append((name, False, getattr(exc, "message", type(exc).__name__)))
        return out

    def close(self) -> None:
        self.registry.close()

    # -- default-disk operations --------------------------------------------------------------
    def put(self, path: str, content: Any, *, disk: str | None = None, overwrite: bool = False, max_size: int | None = None) -> FileMetadata:
        limit = self.validator.policy.max_size if max_size is None else max_size
        return self.disk(disk).put(path, content, overwrite=overwrite, max_size=limit)

    def get(self, path: str, *, disk: str | None = None) -> bytes:
        return self.disk(disk).get(path)

    def open(self, path: str, *, disk: str | None = None) -> BinaryIO:
        return self.disk(disk).open(path)

    def stream(self, path: str, *, disk: str | None = None, chunk_size: int = 65_536) -> Iterator[bytes]:
        return self.disk(disk).stream(path, chunk_size)

    def delete(self, path: str, *, disk: str | None = None) -> bool:
        return self.disk(disk).delete(path)

    def exists(self, path: str, *, disk: str | None = None) -> bool:
        return self.disk(disk).exists(path)

    def size(self, path: str, *, disk: str | None = None) -> int:
        return self.disk(disk).size(path)

    def mime_type(self, path: str, *, disk: str | None = None) -> str:
        return self.disk(disk).mime_type(path)

    def metadata(self, path: str, *, disk: str | None = None) -> FileMetadata:
        return self.disk(disk).metadata(path)

    def files(self, directory: str = "", *, disk: str | None = None, recursive: bool = False) -> list[str]:
        return self.disk(disk).files(directory, recursive=recursive)

    def directories(self, directory: str = "", *, disk: str | None = None, recursive: bool = False) -> list[str]:
        return self.disk(disk).directories(directory, recursive=recursive)

    def create_directory(self, path: str, *, disk: str | None = None) -> None:
        self.disk(disk).create_directory(path)

    def delete_directory(self, path: str, *, disk: str | None = None, recursive: bool = False) -> bool:
        return self.disk(disk).delete_directory(path, recursive=recursive)

    def url(self, path: str, *, disk: str | None = None) -> str:
        return self.disk(disk).url(path)

    def temporary_url(self, path: str, *, disk: str | None = None, expires_in: int = DEFAULT_TEMPORARY_URL_TTL) -> str:
        return self.disk(disk).temporary_url(path, expires_in)

    def copy(self, source: str, destination: str, *, disk: str | None = None, overwrite: bool = False) -> None:
        self.disk(disk).copy(source, destination, overwrite=overwrite)

    def move(self, source: str, destination: str, *, disk: str | None = None, overwrite: bool = False) -> None:
        self.disk(disk).move(source, destination, overwrite=overwrite)

    # -- uploads ------------------------------------------------------------------------------
    def validate(self, content: Any, filename: str, *, validator: FileValidator | None = None) -> ValidatedFile:
        return (validator or self.validator).validate(content, filename)

    def store(
        self,
        directory: str,
        upload: Any,
        *,
        filename: str | None = None,
        disk: str | None = None,
        validator: FileValidator | None = None,
        keep_name: bool = False,
        overwrite: bool = False,
    ) -> StoredFile:
        """Validate an upload (bytes, binary stream or FastAPI ``UploadFile``) and store it.

        The stored name is **generated** (random + the validated extension) unless ``keep_name=True``,
        in which case the sanitised client name is used (and never overwrites unless asked).
        The client's content type is never used: the type is detected from the bytes.
        """
        active = validator or self.validator
        claimed = filename if filename is not None else getattr(upload, "filename", None)
        if not claimed:
            raise StorageConfigurationError("store() needs a filename (or an upload object that has one).")
        checked = active.validate(upload, claimed)
        name = checked.filename if keep_name else generate_filename(checked.extension)
        target = f"{normalize_path(directory, allow_empty=True)}/{name}".lstrip("/")
        stored = self.disk(disk).put(target, upload, overwrite=overwrite, max_size=active.policy.max_size)
        return StoredFile(disk=disk or self.default_disk, path=stored.path, original_name=safe_filename(claimed), size=stored.size, mime_type=checked.mime_type)

    # -- signed links ---------------------------------------------------------------------------
    def verify_signed(self, disk: str, path: str, expires: object, signature: object) -> str:
        """Verify a temporary-URL query for a local/memory disk; returns the normalised path."""
        from fastapi_modular_framework.storage.exceptions import SignedUrlError

        if self.signer is None or not self.registry.has(disk):
            raise SignedUrlError()
        return self.signer.verify(disk, path, expires, signature)
