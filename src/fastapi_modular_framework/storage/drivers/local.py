"""Local filesystem driver.

Everything happens inside one configured root:

* paths are normalised first (no ``..``, absolute paths, drive letters, backslashes, NUL);
* the *resolved* location must still be inside the root, so a symlink pointing outside it is
  refused for reads and writes alike;
* uploads are written to an unpredictable temp file (``.upload-<random>.tmp``, mode 0600, in the
  destination directory) and moved into place atomically; a failed or oversized upload removes
  its temp file, and no half-written file is ever visible;
* without ``overwrite=True`` an existing file is never replaced (``os.link`` fails atomically);
* error messages are fixed and never contain filesystem paths.

Limitation: like any path-based API, a local attacker who can *replace directories inside the
root* between the check and the use could race it. Do not give untrusted users shell access to
the storage directory.
"""

from collections.abc import Iterator
from datetime import datetime, timezone
import logging
import os
from pathlib import Path
import secrets
import shutil
from typing import Any, BinaryIO
from urllib.parse import quote

from fastapi_modular_framework.storage.contracts.storage_driver import DEFAULT_TEMPORARY_URL_TTL, StorageDriver
from fastapi_modular_framework.storage.exceptions import (
    FileAlreadyExistsError,
    FileTooLargeError,
    InvalidPathError,
    PrivateFileError,
    StorageConfigurationError,
    StorageFileNotFoundError,
    StorageIOError,
)
from fastapi_modular_framework.storage.metadata import FileMetadata
from fastapi_modular_framework.storage.paths import TEMP_PREFIX, normalize_path
from fastapi_modular_framework.storage.signing import UrlSigner
from fastapi_modular_framework.storage.streams import iter_chunks
from fastapi_modular_framework.storage.validation import mime as mimelib
from fastapi_modular_framework.storage.visibility import Visibility

logger = logging.getLogger(__name__)
_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)


class LocalDriver(StorageDriver):
    driver = "local"

    def __init__(
        self,
        root: str | Path,
        *,
        name: str = "local",
        visibility: Visibility = Visibility.PRIVATE,
        url_base: str | None = None,
        temporary_url_base: str | None = None,
        signer: UrlSigner | None = None,
    ) -> None:
        self.name = name
        self.visibility = visibility
        self._root = Path(root)
        self._url_base = url_base.rstrip("/") if url_base else None
        self._temp_base = temporary_url_base.rstrip("/") if temporary_url_base else None
        self._signer = signer
        self._file_mode = 0o644 if visibility is Visibility.PUBLIC else 0o600
        self._dir_mode = 0o755 if visibility is Visibility.PUBLIC else 0o700

    def __repr__(self) -> str:
        return f"LocalDriver(name={self.name!r}, visibility={self.visibility.value!r})"

    # -- path safety ------------------------------------------------------------------------
    def _real_root(self) -> str:
        return os.path.realpath(self._root)

    @staticmethod
    def _inside(root: str, candidate: str) -> bool:
        return candidate == root or candidate.startswith(root + os.sep)

    def _locate(self, path: str, *, follow: bool = True, allow_empty: bool = False) -> tuple[str, str]:
        """``(relative path, absolute path)``. ``follow=False`` leaves a final symlink unresolved (for writes/deletes)."""
        rel = normalize_path(path, allow_empty=allow_empty)
        root = self._real_root()
        joined = os.path.join(root, *rel.split("/")) if rel else root
        if follow or not rel:
            resolved = os.path.realpath(joined)
        else:
            resolved = os.path.join(os.path.realpath(os.path.dirname(joined)), os.path.basename(joined))
        if not self._inside(root, resolved):
            raise InvalidPathError()  # symlink (or other trick) leading outside the root
        return rel, resolved

    def _fail(self, exc: OSError, action: str) -> StorageIOError:
        logger.warning("Storage disk %s: %s failed (%s)", self.name, action, type(exc).__name__)
        return StorageIOError()

    # -- writing ------------------------------------------------------------------------------
    def put(self, path: str, content: Any, *, overwrite: bool = False, max_size: int | None = None) -> FileMetadata:
        rel, target = self._locate(path, follow=False)
        parent = os.path.dirname(target)
        try:
            os.makedirs(parent, mode=self._dir_mode, exist_ok=True)
            if not self._inside(self._real_root(), os.path.realpath(parent)):
                raise InvalidPathError()
            if os.path.isdir(target):
                raise FileAlreadyExistsError("A directory with this name already exists.")
            self._write_atomic(parent, target, content, overwrite, max_size)
        except OSError as exc:
            raise self._fail(exc, "write") from exc
        return self.metadata(rel)

    def _write_atomic(self, parent: str, target: str, content: Any, overwrite: bool, max_size: int | None) -> None:
        # 128 random bits, created exclusively with mode 0600: neither guessable nor pre-creatable by an attacker
        temp = os.path.join(parent, f"{TEMP_PREFIX}{secrets.token_hex(16)}.tmp")
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_CLOEXEC", 0) | _NOFOLLOW, 0o600)
        try:
            written = 0
            with os.fdopen(fd, "wb") as handle:
                for chunk in iter_chunks(content):
                    written += len(chunk)
                    if max_size is not None and written > max_size:
                        raise FileTooLargeError()
                    handle.write(chunk)
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(temp, self._file_mode)
            if overwrite:
                os.replace(temp, target)
            else:
                self._link_no_clobber(temp, target)
        finally:
            try:
                os.unlink(temp)  # already gone after os.replace; removes the temp on every failure path
            except FileNotFoundError:
                pass

    @staticmethod
    def _link_no_clobber(source: str, target: str) -> None:
        """Publish ``source`` at ``target`` atomically, failing if ``target`` exists."""
        try:
            os.link(source, target)
        except FileExistsError:
            raise FileAlreadyExistsError() from None
        except OSError:  # filesystem without hard links: best-effort exclusive create
            if os.path.lexists(target):
                raise FileAlreadyExistsError() from None
            os.rename(source, target)

    # -- reading ------------------------------------------------------------------------------
    def _file(self, path: str) -> str:
        _, resolved = self._locate(path)
        if not os.path.isfile(resolved):
            raise StorageFileNotFoundError()
        return resolved

    def open(self, path: str) -> BinaryIO:
        resolved = self._file(path)
        try:
            fd = os.open(resolved, os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | _NOFOLLOW)
            return os.fdopen(fd, "rb")
        except FileNotFoundError:
            raise StorageFileNotFoundError() from None
        except OSError as exc:
            raise self._fail(exc, "read") from exc

    def get(self, path: str) -> bytes:
        with self.open(path) as handle:
            try:
                return handle.read()
            except OSError as exc:
                raise self._fail(exc, "read") from exc

    def stream(self, path: str, chunk_size: int = 65_536) -> Iterator[bytes]:
        handle = self.open(path)
        try:
            while chunk := handle.read(chunk_size):
                yield chunk
        except OSError as exc:
            raise self._fail(exc, "read") from exc
        finally:
            handle.close()

    def exists(self, path: str) -> bool:
        try:
            _, resolved = self._locate(path)
        except InvalidPathError:
            return False  # a path we would refuse to touch is reported as "not there"
        return os.path.isfile(resolved)

    def size(self, path: str) -> int:
        try:
            return os.stat(self._file(path)).st_size
        except OSError as exc:
            raise self._fail(exc, "stat") from exc

    def mime_type(self, path: str) -> str:
        with self.open(path) as handle:
            return mimelib.detect(handle.read(mimelib.HEAD_SIZE), path)

    def metadata(self, path: str) -> FileMetadata:
        resolved = self._file(path)
        try:
            info = os.stat(resolved)
        except OSError as exc:
            raise self._fail(exc, "stat") from exc
        return FileMetadata(
            path=normalize_path(path),
            size=info.st_size,
            mime_type=self.mime_type(path),
            last_modified=datetime.fromtimestamp(info.st_mtime, tz=timezone.utc),
            visibility=self.visibility,
        )

    # -- deleting -----------------------------------------------------------------------------
    def delete(self, path: str) -> bool:
        _, target = self._locate(path, follow=False)
        try:
            if os.path.isdir(target) and not os.path.islink(target):
                return False  # directories are removed with delete_directory()
            os.unlink(target)  # a symlink is removed itself, never followed
            return True
        except FileNotFoundError:
            return False
        except OSError as exc:
            raise self._fail(exc, "delete") from exc

    # -- listing ------------------------------------------------------------------------------
    def _walk(self, directory: str, recursive: bool) -> tuple[list[str], list[str]]:
        rel, base = self._locate(directory, allow_empty=True)
        if not os.path.isdir(base):
            if rel:
                raise StorageFileNotFoundError()
            return [], []
        files: list[str] = []
        dirs: list[str] = []

        def scan(current: str, prefix: str) -> None:
            try:
                entries = sorted(os.scandir(current), key=lambda e: e.name)
            except OSError as exc:
                raise self._fail(exc, "list") from exc
            for entry in entries:
                if entry.name.startswith(TEMP_PREFIX) or entry.is_symlink():
                    continue  # in-progress uploads and symlinks are never listed
                relative = f"{prefix}{entry.name}"
                if entry.is_dir(follow_symlinks=False):
                    dirs.append(relative)
                    if recursive:
                        scan(entry.path, relative + "/")
                elif entry.is_file(follow_symlinks=False):
                    files.append(relative)

        scan(base, f"{rel}/" if rel else "")
        return sorted(files), sorted(dirs)

    def files(self, directory: str = "", *, recursive: bool = False) -> list[str]:
        return self._walk(directory, recursive)[0]

    def directories(self, directory: str = "", *, recursive: bool = False) -> list[str]:
        return self._walk(directory, recursive)[1]

    def create_directory(self, path: str) -> None:
        _, target = self._locate(path, follow=False)
        try:
            os.makedirs(target, mode=self._dir_mode, exist_ok=True)
            if not self._inside(self._real_root(), os.path.realpath(target)):
                raise InvalidPathError()
        except OSError as exc:
            raise self._fail(exc, "mkdir") from exc

    def delete_directory(self, path: str, *, recursive: bool = False) -> bool:
        _, target = self._locate(path, follow=False)
        if target == self._real_root():
            raise InvalidPathError("The disk root cannot be deleted.")
        if os.path.islink(target) or not os.path.isdir(target):
            return False
        try:
            if recursive:
                shutil.rmtree(target)  # does not follow symlinks inside
            else:
                os.rmdir(target)
            return True
        except OSError as exc:
            if not recursive and os.listdir(target):
                return False  # not empty: nothing deleted
            raise self._fail(exc, "rmdir") from exc

    # -- URLs ---------------------------------------------------------------------------------
    def url(self, path: str) -> str:
        if self.visibility is not Visibility.PUBLIC or not self._url_base:
            raise PrivateFileError()
        rel = normalize_path(path)
        return f"{self._url_base}/{quote(rel)}"

    def temporary_url(self, path: str, expires_in: int = DEFAULT_TEMPORARY_URL_TTL) -> str:
        if self._signer is None or not self._temp_base:
            raise StorageConfigurationError("Temporary URLs are not configured for this disk.")
        rel = normalize_path(path)
        if not self.exists(rel):
            raise StorageFileNotFoundError()
        return f"{self._temp_base}/{quote(self.name)}?{self._signer.query(self.name, rel, expires_in)}"

    # -- copy / move --------------------------------------------------------------------------
    def copy(self, source: str, destination: str, *, overwrite: bool = False) -> None:
        with self.open(source) as handle:
            self.put(destination, handle, overwrite=overwrite)

    def move(self, source: str, destination: str, *, overwrite: bool = False) -> None:
        src = self._file(source)
        _, target = self._locate(destination, follow=False)
        try:
            os.makedirs(os.path.dirname(target), mode=self._dir_mode, exist_ok=True)
            if not self._inside(self._real_root(), os.path.realpath(os.path.dirname(target))):
                raise InvalidPathError()
            if overwrite:
                if os.path.isdir(target):
                    raise FileAlreadyExistsError("A directory with this name already exists.")
                os.replace(src, target)
            else:
                self._link_no_clobber(src, target)
                if os.path.exists(src):  # (the rename fallback has already moved it)
                    os.unlink(src)
        except OSError as exc:
            raise self._fail(exc, "move") from exc

    # -- diagnostics --------------------------------------------------------------------------
    def check(self, *, connect: bool = False) -> None:
        root = self._root if self._root.is_absolute() else Path.cwd() / self._root
        if root.exists():
            if not root.is_dir():
                raise StorageConfigurationError("The storage root exists but is not a directory.")
            probe = root
        else:  # not created until the first write: the nearest existing parent must be writable
            probe = next((p for p in root.parents if p.exists()), Path("/"))
        if not os.access(probe, os.W_OK | os.X_OK):
            raise StorageConfigurationError("The storage root is not writable by this process.")
        if root.exists() and not os.access(root, os.R_OK):
            raise StorageConfigurationError("The storage root is not readable by this process.")

    def is_ready(self) -> bool:
        return self._root.is_dir()
