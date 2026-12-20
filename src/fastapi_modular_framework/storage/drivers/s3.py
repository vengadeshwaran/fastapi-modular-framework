"""S3-compatible driver (AWS S3, MinIO, Cloudflare R2, DigitalOcean Spaces, ...) on boto3.

* ``boto3`` is an optional dependency, imported only when this disk is first *used*; without it
  you get a :class:`StorageDependencyError` that says how to install it.
* Credentials come from settings (``SecretStr``) or - when none are configured - boto3's normal
  credential chain (environment, shared config, instance role). They are never logged, never part
  of an error message and never in ``repr``.
* Failures are never reported as success: provider errors become :class:`StorageIOError`
  with a fixed message (provider text, bucket and endpoint are not echoed).
* No ACLs are set. Objects are as public as your bucket policy makes them; ``url()`` therefore
  only works when ``STORAGE_S3_PUBLIC_URL`` is configured, and private disks use presigned URLs.
* ``overwrite=False`` is a check-then-write (S3 has no portable "create only"); concurrent writers
  to the same key can still race. Use generated, unique keys (``StorageManager.store``).
"""

from collections.abc import Iterator
from datetime import timezone
import io
import logging
from typing import Any, BinaryIO
from urllib.parse import quote

from fastapi_modular_framework.storage.contracts.storage_driver import DEFAULT_TEMPORARY_URL_TTL, StorageDriver
from fastapi_modular_framework.storage.exceptions import (
    FileAlreadyExistsError,
    FileTooLargeError,
    InvalidPathError,
    PrivateFileError,
    StorageConfigurationError,
    StorageDependencyError,
    StorageException,
    StorageFileNotFoundError,
    StorageIOError,
)
from fastapi_modular_framework.storage.metadata import FileMetadata
from fastapi_modular_framework.storage.paths import normalize_path
from fastapi_modular_framework.storage.signing import MAX_TTL
from fastapi_modular_framework.storage.streams import iter_chunks
from fastapi_modular_framework.storage.validation import mime as mimelib
from fastapi_modular_framework.storage.visibility import Visibility

logger = logging.getLogger(__name__)
_MISSING = {"404", "NoSuchKey", "NotFound", "NoSuchBucket"}
_DENIED = {"403", "AccessDenied", "InvalidAccessKeyId", "SignatureDoesNotMatch", "ExpiredToken", "InvalidToken"}


class _CountingReader:
    """File-like adapter over chunks that enforces the size limit while boto3 streams the upload."""

    def __init__(self, chunks: Iterator[bytes], max_size: int | None) -> None:
        self._chunks, self._max, self._buffer, self.total = chunks, max_size, b"", 0

    def read(self, size: int = -1) -> bytes:
        while size < 0 or len(self._buffer) < size:
            chunk = next(self._chunks, None)
            if chunk is None:
                break
            self.total += len(chunk)
            if self._max is not None and self.total > self._max:
                raise FileTooLargeError()
            self._buffer += chunk
        if size < 0:
            data, self._buffer = self._buffer, b""
        else:
            data, self._buffer = self._buffer[:size], self._buffer[size:]
        return data


class S3Driver(StorageDriver):
    driver = "s3"

    def __init__(
        self,
        *,
        bucket: str,
        name: str = "s3",
        region: str = "",
        endpoint: str = "",
        access_key: str = "",
        secret_key: str = "",
        session_token: str = "",
        public_url: str = "",
        timeout: int = 15,
        client: Any = None,
    ) -> None:
        if not bucket:
            raise StorageConfigurationError("STORAGE_S3_BUCKET is required for the s3 disk.")
        self.name = name
        self.visibility = Visibility.PUBLIC if public_url else Visibility.PRIVATE
        self._bucket, self._region, self._endpoint = bucket, region, endpoint
        self._access_key, self._secret_key, self._session_token = access_key, secret_key, session_token
        self._public_url = public_url.rstrip("/")
        self._timeout = timeout
        self._client_obj = client  # injectable for tests; otherwise built lazily

    def __repr__(self) -> str:
        return f"S3Driver(name={self.name!r}, bucket={self._bucket!r})"  # never credentials or endpoint

    # -- client -------------------------------------------------------------------------------
    @property
    def _client(self) -> Any:
        if self._client_obj is None:
            try:
                import boto3  # lazy: only when the s3 disk is actually used
                from botocore.config import Config
            except ImportError:
                raise StorageDependencyError(
                    "The s3 disk needs boto3: pip install -r requirements-storage.txt"
                ) from None
            config = Config(
                connect_timeout=self._timeout,
                read_timeout=self._timeout,
                retries={"max_attempts": 2},
                s3={"addressing_style": "path"} if self._endpoint else {},
            )
            credentials: dict[str, str] = {}
            if self._access_key:
                credentials = {"aws_access_key_id": self._access_key, "aws_secret_access_key": self._secret_key}
                if self._session_token:
                    credentials["aws_session_token"] = self._session_token
            self._client_obj = boto3.client(
                "s3",
                region_name=self._region or None,
                endpoint_url=self._endpoint or None,
                config=config,
                **credentials,
            )
        return self._client_obj

    def _map(self, exc: Exception) -> StorageException:
        if isinstance(exc, StorageException):
            return exc
        code = ""
        response = getattr(exc, "response", None)
        if isinstance(response, dict):
            code = str(response.get("Error", {}).get("Code", ""))
        logger.warning("Storage disk %s: provider call failed (%s %s)", self.name, type(exc).__name__, code)
        if code in _MISSING:
            return StorageFileNotFoundError()
        if code in _DENIED:
            return StorageIOError("The storage provider denied access (check the credentials and permissions).")
        return StorageIOError("The storage provider is unavailable or returned an error.")

    def _call(self, action: str, **kwargs: Any) -> Any:
        try:
            return getattr(self._client, action)(**kwargs)
        except Exception as exc:  # noqa: BLE001 - mapped to safe, fixed messages
            raise self._map(exc) from exc

    def _head(self, key: str) -> dict[str, Any]:
        return self._call("head_object", Bucket=self._bucket, Key=key)  # type: ignore[no-any-return]

    # -- operations ---------------------------------------------------------------------------
    def put(self, path: str, content: Any, *, overwrite: bool = False, max_size: int | None = None) -> FileMetadata:
        key = normalize_path(path)
        if not overwrite and self.exists(key):
            raise FileAlreadyExistsError()
        chunks = iter_chunks(content)
        first = next(chunks, b"")
        reader = _CountingReader(_chain(first, chunks), max_size)
        extra = {"ContentType": mimelib.detect(first[: mimelib.HEAD_SIZE], key)}
        try:
            self._client.upload_fileobj(reader, self._bucket, key, ExtraArgs=extra)
        except Exception as exc:  # noqa: BLE001
            raise self._map(exc) from exc
        return self.metadata(key)

    def get(self, path: str) -> bytes:
        key = normalize_path(path)
        response = self._call("get_object", Bucket=self._bucket, Key=key)
        try:
            return response["Body"].read()  # type: ignore[no-any-return]
        except Exception as exc:  # noqa: BLE001
            raise self._map(exc) from exc
        finally:
            _close(response.get("Body"))

    def open(self, path: str) -> BinaryIO:
        return io.BytesIO(self.get(path))  # objects are fetched whole; use stream() for large ones

    def stream(self, path: str, chunk_size: int = 65_536) -> Iterator[bytes]:
        key = normalize_path(path)
        response = self._call("get_object", Bucket=self._bucket, Key=key)
        body = response["Body"]
        try:
            while chunk := body.read(chunk_size):
                yield chunk
        except Exception as exc:  # noqa: BLE001
            raise self._map(exc) from exc
        finally:
            _close(body)

    def delete(self, path: str) -> bool:
        key = normalize_path(path)
        existed = self.exists(key)
        self._call("delete_object", Bucket=self._bucket, Key=key)
        return existed

    def exists(self, path: str) -> bool:
        try:
            key = normalize_path(path)
        except InvalidPathError:
            return False  # same answer as the other drivers
        try:
            self._head(key)
        except StorageFileNotFoundError:
            return False
        return True  # any other failure raises: "provider down" is never reported as "missing"

    def size(self, path: str) -> int:
        return int(self._head(normalize_path(path))["ContentLength"])

    def mime_type(self, path: str) -> str:
        return mimelib.canonical(str(self._head(normalize_path(path)).get("ContentType") or mimelib.OCTET))

    def metadata(self, path: str) -> FileMetadata:
        key = normalize_path(path)
        head = self._head(key)
        modified = head.get("LastModified")
        if modified is not None and modified.tzinfo is None:
            modified = modified.replace(tzinfo=timezone.utc)
        return FileMetadata(
            key, int(head["ContentLength"]), mimelib.canonical(str(head.get("ContentType") or mimelib.OCTET)), modified, self.visibility
        )

    def _list(self, directory: str, recursive: bool) -> tuple[list[str], list[str]]:
        prefix = normalize_path(directory, allow_empty=True)
        prefix = f"{prefix}/" if prefix else ""
        files: list[str] = []
        dirs: set[str] = set()
        token: str | None = None
        while True:
            args: dict[str, Any] = {"Bucket": self._bucket, "Prefix": prefix}
            if not recursive:
                args["Delimiter"] = "/"
            if token:
                args["ContinuationToken"] = token
            page = self._call("list_objects_v2", **args)
            for item in page.get("Contents", []):
                key = item["Key"]
                if key == prefix or key.endswith("/"):
                    if key != prefix:
                        dirs.add(key.rstrip("/"))
                    continue
                files.append(key)
                if recursive:
                    parts = key[len(prefix):].split("/")
                    dirs.update(prefix + "/".join(parts[:i]) for i in range(1, len(parts)))
            for common in page.get("CommonPrefixes", []):
                dirs.add(common["Prefix"].rstrip("/"))
            if not page.get("IsTruncated"):
                return sorted(files), sorted(dirs)
            token = page.get("NextContinuationToken")

    def files(self, directory: str = "", *, recursive: bool = False) -> list[str]:
        return self._list(directory, recursive)[0]

    def directories(self, directory: str = "", *, recursive: bool = False) -> list[str]:
        return self._list(directory, recursive)[1]

    def create_directory(self, path: str) -> None:
        self._call("put_object", Bucket=self._bucket, Key=normalize_path(path) + "/", Body=b"")

    def delete_directory(self, path: str, *, recursive: bool = False) -> bool:
        rel = normalize_path(path)
        files, _ = self._list(rel, True)
        if files and not recursive:
            return False
        for key in files:
            self._call("delete_object", Bucket=self._bucket, Key=key)
        marker = self.exists(rel + "/")
        self._call("delete_object", Bucket=self._bucket, Key=rel + "/")
        return bool(files) or marker

    def url(self, path: str) -> str:
        if not self._public_url:
            raise PrivateFileError()
        return f"{self._public_url}/{quote(normalize_path(path))}"

    def temporary_url(self, path: str, expires_in: int = DEFAULT_TEMPORARY_URL_TTL) -> str:
        key = normalize_path(path)
        if not isinstance(expires_in, int) or isinstance(expires_in, bool) or not 1 <= expires_in <= MAX_TTL:
            raise StorageConfigurationError(f"expires_in must be between 1 and {MAX_TTL} seconds.")
        try:  # signed locally with the configured credentials: no network call
            return self._client.generate_presigned_url(  # type: ignore[no-any-return]
                "get_object", Params={"Bucket": self._bucket, "Key": key}, ExpiresIn=expires_in
            )
        except Exception as exc:  # noqa: BLE001
            raise self._map(exc) from exc

    def copy(self, source: str, destination: str, *, overwrite: bool = False) -> None:
        src, dst = normalize_path(source), normalize_path(destination)
        if not self.exists(src):
            raise StorageFileNotFoundError()
        if not overwrite and self.exists(dst):
            raise FileAlreadyExistsError()
        self._call("copy_object", Bucket=self._bucket, Key=dst, CopySource={"Bucket": self._bucket, "Key": src})

    def move(self, source: str, destination: str, *, overwrite: bool = False) -> None:
        if normalize_path(source) == normalize_path(destination):
            if not overwrite:
                raise FileAlreadyExistsError()
            return
        self.copy(source, destination, overwrite=overwrite)
        self._call("delete_object", Bucket=self._bucket, Key=normalize_path(source))

    def check(self, *, connect: bool = False) -> None:
        if self._client_obj is None:
            try:
                import boto3  # noqa: F401
            except ImportError:
                raise StorageDependencyError("The s3 disk needs boto3: pip install -r requirements-storage.txt") from None
        if connect:
            self._call("head_bucket", Bucket=self._bucket)

    def close(self) -> None:
        client, self._client_obj = self._client_obj, None
        close = getattr(client, "close", None)
        if callable(close):
            close()


def _chain(first: bytes, rest: Iterator[bytes]) -> Iterator[bytes]:
    if first:
        yield first
    yield from rest


def _close(body: Any) -> None:
    close = getattr(body, "close", None)
    if callable(close):
        close()


def build(settings: Any, name: str = "s3") -> S3Driver:
    """Create the driver from settings (secrets are unwrapped here, once, and stay private)."""
    return S3Driver(
        bucket=settings.STORAGE_S3_BUCKET,
        name=name,
        region=settings.STORAGE_S3_REGION,
        endpoint=settings.STORAGE_S3_ENDPOINT,
        access_key=settings.STORAGE_S3_ACCESS_KEY.get_secret_value(),
        secret_key=settings.STORAGE_S3_SECRET_KEY.get_secret_value(),
        session_token=settings.STORAGE_S3_SESSION_TOKEN.get_secret_value(),
        public_url=settings.STORAGE_S3_PUBLIC_URL,
        timeout=settings.STORAGE_S3_TIMEOUT,
    )
