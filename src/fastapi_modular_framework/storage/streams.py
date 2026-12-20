"""Turn the many shapes of "file content" into bounded chunks without loading everything in memory."""

from collections.abc import Iterable, Iterator
from typing import Any

from fastapi_modular_framework.storage.exceptions import FileValidationError

CHUNK_SIZE = 64 * 1024


def unwrap(content: Any) -> Any:
    """Accept Starlette/FastAPI ``UploadFile``-like objects (anything exposing ``.file``)."""
    inner = getattr(content, "file", None)
    return inner if inner is not None and hasattr(inner, "read") else content


def iter_chunks(content: Any, chunk_size: int = CHUNK_SIZE) -> Iterator[bytes]:
    """Yield ``bytes`` chunks from bytes, str (UTF-8), a binary stream, an UploadFile or an iterable of bytes."""
    content = unwrap(content)
    if isinstance(content, (bytes, bytearray, memoryview)):
        data = bytes(content)
        for start in range(0, len(data), chunk_size):
            yield data[start : start + chunk_size]
        return
    if isinstance(content, str):
        yield from iter_chunks(content.encode("utf-8"), chunk_size)
        return
    if hasattr(content, "read"):
        while True:
            chunk = content.read(chunk_size)
            if not chunk:
                return
            if not isinstance(chunk, (bytes, bytearray)):
                raise FileValidationError("File streams must be opened in binary mode.")
            yield bytes(chunk)
    if isinstance(content, Iterable):
        for chunk in content:
            if not isinstance(chunk, (bytes, bytearray)):
                raise FileValidationError("File content must be bytes.")
            if chunk:
                yield bytes(chunk)
        return
    raise FileValidationError("Unsupported file content type.")
