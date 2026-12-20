"""The contract every storage driver follows.

Operations are synchronous (file and object-store I/O); call them from async code with
``await run_in_threadpool(...)`` / ``asyncio.to_thread``. Paths are relative, forward-slash,
and validated by :func:`fastapi_modular_framework.storage.paths.normalize_path` - drivers never see raw user input.
"""

import abc
from collections.abc import Iterator
from typing import Any, BinaryIO, ClassVar

from fastapi_modular_framework.storage.metadata import FileMetadata
from fastapi_modular_framework.storage.visibility import Visibility

DEFAULT_TEMPORARY_URL_TTL = 3600


class StorageDriver(abc.ABC):
    driver: ClassVar[str] = "abstract"
    name: str = ""
    visibility: Visibility = Visibility.PRIVATE

    @abc.abstractmethod
    def put(self, path: str, content: Any, *, overwrite: bool = False, max_size: int | None = None) -> FileMetadata:
        """Store bytes, text, a binary stream, an UploadFile or an iterable of bytes.

        Never replaces an existing file unless ``overwrite=True`` (else :class:`FileAlreadyExistsError`).
        ``max_size`` is enforced while streaming; a failed or oversized upload leaves nothing behind.
        """

    @abc.abstractmethod
    def get(self, path: str) -> bytes: ...

    @abc.abstractmethod
    def open(self, path: str) -> BinaryIO:
        """A binary read stream; the caller closes it."""

    @abc.abstractmethod
    def stream(self, path: str, chunk_size: int = 65_536) -> Iterator[bytes]: ...

    @abc.abstractmethod
    def delete(self, path: str) -> bool:
        """Delete a file; ``False`` if it did not exist (idempotent)."""

    @abc.abstractmethod
    def exists(self, path: str) -> bool: ...

    @abc.abstractmethod
    def size(self, path: str) -> int: ...

    @abc.abstractmethod
    def mime_type(self, path: str) -> str:
        """Detected from the stored content where possible, not from what a client claimed."""

    @abc.abstractmethod
    def metadata(self, path: str) -> FileMetadata: ...

    @abc.abstractmethod
    def files(self, directory: str = "", *, recursive: bool = False) -> list[str]: ...

    @abc.abstractmethod
    def directories(self, directory: str = "", *, recursive: bool = False) -> list[str]: ...

    @abc.abstractmethod
    def create_directory(self, path: str) -> None: ...

    @abc.abstractmethod
    def delete_directory(self, path: str, *, recursive: bool = False) -> bool: ...

    @abc.abstractmethod
    def url(self, path: str) -> str:
        """Direct URL. Only public disks have one; private disks raise :class:`PrivateFileError`."""

    @abc.abstractmethod
    def temporary_url(self, path: str, expires_in: int = DEFAULT_TEMPORARY_URL_TTL) -> str:
        """An expiring signed URL for a private (or public) file."""

    @abc.abstractmethod
    def copy(self, source: str, destination: str, *, overwrite: bool = False) -> None: ...

    @abc.abstractmethod
    def move(self, source: str, destination: str, *, overwrite: bool = False) -> None: ...

    def check(self, *, connect: bool = False) -> None:
        """Verify configuration (and with ``connect=True`` connectivity); raise a StorageException. Sends no data."""

    def close(self) -> None:
        """Release resources (idempotent)."""
