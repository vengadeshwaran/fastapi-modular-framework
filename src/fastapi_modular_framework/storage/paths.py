"""Storage path normalisation: the single gate every driver uses before touching anything.

A storage path is a relative, forward-slash path such as ``documents/report.pdf``. Anything that
could address a place outside the disk is rejected rather than "fixed": absolute paths, drive
letters, backslashes (Windows separators), ``..`` segments, NUL and control characters.
"""

import re

from fastapi_modular_framework.storage.exceptions import InvalidPathError

MAX_PATH_LENGTH = 1024
MAX_SEGMENT_LENGTH = 255
TEMP_PREFIX = ".upload-"  # reserved for in-progress uploads; never addressable
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_DRIVE = re.compile(r"^[A-Za-z]:")


def normalize_path(path: object, *, allow_empty: bool = False) -> str:
    """Return the canonical form of ``path`` or raise :class:`InvalidPathError`."""
    if not isinstance(path, str):
        raise InvalidPathError()
    if len(path) > MAX_PATH_LENGTH or _CONTROL.search(path) or "\\" in path:
        raise InvalidPathError()
    if path.startswith("/") or _DRIVE.match(path):
        raise InvalidPathError()
    segments: list[str] = []
    for segment in path.split("/"):
        if segment in ("", "."):
            continue
        if (
            segment == ".."
            or len(segment) > MAX_SEGMENT_LENGTH
            or segment.endswith((" ", "."))  # Windows silently strips these ("..." / "a. " tricks)
            or segment.startswith(TEMP_PREFIX)
        ):
            raise InvalidPathError()
        segments.append(segment)
    if not segments and not allow_empty:
        raise InvalidPathError()
    return "/".join(segments)
