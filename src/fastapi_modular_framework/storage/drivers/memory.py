"""In-memory driver: for tests (swap it in with ``StorageManager.swap_disk``) and throwaway data.

It follows the same contract and path rules as every other driver. Contents live in the
instance only (never module state), so applications and tests cannot share files by accident.
"""

from collections.abc import Iterator
from datetime import datetime, timezone
import io
import threading
from typing import Any, BinaryIO
from urllib.parse import quote

from fastapi_modular_framework.storage.contracts.storage_driver import DEFAULT_TEMPORARY_URL_TTL, StorageDriver
from fastapi_modular_framework.storage.exceptions import (
    FileAlreadyExistsError,
    FileTooLargeError,
    PrivateFileError,
    StorageConfigurationError,
    StorageFileNotFoundError,
)
from fastapi_modular_framework.storage.metadata import FileMetadata
from fastapi_modular_framework.storage.paths import normalize_path
from fastapi_modular_framework.storage.signing import UrlSigner
from fastapi_modular_framework.storage.streams import iter_chunks
from fastapi_modular_framework.storage.validation import mime as mimelib
from fastapi_modular_framework.storage.visibility import Visibility


class MemoryDriver(StorageDriver):
    driver = "memory"

    def __init__(
        self,
        *,
        name: str = "memory",
        visibility: Visibility = Visibility.PRIVATE,
        url_base: str = "/storage",
        temporary_url_base: str = "/storage/temporary",
        signer: UrlSigner | None = None,
    ) -> None:
        self.name = name
        self.visibility = visibility
        self._url_base = url_base.rstrip("/")
        self._temp_base = temporary_url_base.rstrip("/")
        self._signer = signer
        self._files: dict[str, tuple[bytes, datetime]] = {}
        self._dirs: set[str] = set()
        self._lock = threading.Lock()

    def _get(self, path: str) -> tuple[str, bytes, datetime]:
        rel = normalize_path(path)
        with self._lock:
            entry = self._files.get(rel)
        if entry is None:
            raise StorageFileNotFoundError()
        return rel, entry[0], entry[1]

    def put(self, path: str, content: Any, *, overwrite: bool = False, max_size: int | None = None) -> FileMetadata:
        rel = normalize_path(path)
        buffer = io.BytesIO()
        for chunk in iter_chunks(content):
            if max_size is not None and buffer.tell() + len(chunk) > max_size:
                raise FileTooLargeError()
            buffer.write(chunk)
        with self._lock:
            if rel in self._files and not overwrite:
                raise FileAlreadyExistsError()
            self._files[rel] = (buffer.getvalue(), datetime.now(timezone.utc))
        return self.metadata(rel)

    def get(self, path: str) -> bytes:
        return self._get(path)[1]

    def open(self, path: str) -> BinaryIO:
        return io.BytesIO(self._get(path)[1])

    def stream(self, path: str, chunk_size: int = 65_536) -> Iterator[bytes]:
        data = self._get(path)[1]
        for start in range(0, len(data), chunk_size):
            yield data[start : start + chunk_size]

    def delete(self, path: str) -> bool:
        with self._lock:
            return self._files.pop(normalize_path(path), None) is not None

    def exists(self, path: str) -> bool:
        try:
            self._get(path)
        except (StorageFileNotFoundError, ValueError):
            return False
        return True

    def size(self, path: str) -> int:
        return len(self._get(path)[1])

    def mime_type(self, path: str) -> str:
        rel, data, _ = self._get(path)
        return mimelib.detect(data[: mimelib.HEAD_SIZE], rel)

    def metadata(self, path: str) -> FileMetadata:
        rel, data, modified = self._get(path)
        return FileMetadata(rel, len(data), mimelib.detect(data[: mimelib.HEAD_SIZE], rel), modified, self.visibility)

    def _children(self, directory: str, recursive: bool, want_dirs: bool) -> list[str]:
        prefix = normalize_path(directory, allow_empty=True)
        prefix = f"{prefix}/" if prefix else ""
        with self._lock:
            names = list(self._files)
            dirs = set(self._dirs)
        found: set[str] = set()
        for name in names:
            if not name.startswith(prefix):
                continue
            rest = name[len(prefix):]
            parts = rest.split("/")
            if want_dirs:
                for i in range(1, len(parts)):
                    if recursive or i == 1:
                        found.add(prefix + "/".join(parts[:i]))
            elif recursive or len(parts) == 1:
                found.add(name)
        if want_dirs:
            for d in dirs:
                if d.startswith(prefix) and d != prefix.rstrip("/") and (recursive or "/" not in d[len(prefix):]):
                    found.add(d)
        return sorted(found)

    def files(self, directory: str = "", *, recursive: bool = False) -> list[str]:
        return self._children(directory, recursive, want_dirs=False)

    def directories(self, directory: str = "", *, recursive: bool = False) -> list[str]:
        return self._children(directory, recursive, want_dirs=True)

    def create_directory(self, path: str) -> None:
        rel = normalize_path(path)
        with self._lock:
            parts = rel.split("/")
            self._dirs.update("/".join(parts[:i]) for i in range(1, len(parts) + 1))

    def delete_directory(self, path: str, *, recursive: bool = False) -> bool:
        rel = normalize_path(path)
        with self._lock:
            inside = [n for n in self._files if n.startswith(rel + "/")]
            if inside and not recursive:
                return False
            for name in inside:
                del self._files[name]
            existed = bool(inside) or rel in self._dirs
            self._dirs = {d for d in self._dirs if d != rel and not d.startswith(rel + "/")}
        return existed

    def url(self, path: str) -> str:
        if self.visibility is not Visibility.PUBLIC:
            raise PrivateFileError()
        return f"{self._url_base}/{quote(normalize_path(path))}"

    def temporary_url(self, path: str, expires_in: int = DEFAULT_TEMPORARY_URL_TTL) -> str:
        if self._signer is None:
            raise StorageConfigurationError("Temporary URLs are not configured for this disk.")
        rel = self._get(path)[0]
        return f"{self._temp_base}/{quote(self.name)}?{self._signer.query(self.name, rel, expires_in)}"

    def copy(self, source: str, destination: str, *, overwrite: bool = False) -> None:
        self.put(destination, self._get(source)[1], overwrite=overwrite)

    def move(self, source: str, destination: str, *, overwrite: bool = False) -> None:
        data = self._get(source)[1]
        if normalize_path(source) == normalize_path(destination):
            if not overwrite:
                raise FileAlreadyExistsError()
            return
        self.put(destination, data, overwrite=overwrite)
        self.delete(source)
