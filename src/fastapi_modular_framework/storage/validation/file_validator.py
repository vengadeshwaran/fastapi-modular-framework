"""Centralised upload validation: size, filename, extension and *content* checks.

The extension is never trusted on its own: the file's first bytes are inspected and must agree
with it (``malware.exe`` renamed to ``cat.png`` is rejected because the content is not a PNG).
Files are validated from a bounded head sample, never loaded fully into memory.
"""

from dataclasses import dataclass, field
import os
import re
import secrets
from typing import Any
import unicodedata

from fastapi_modular_framework.storage.exceptions import FileTooLargeError, FileValidationError
from fastapi_modular_framework.storage.streams import unwrap
from fastapi_modular_framework.storage.validation import mime as mimelib

#: Extensions that can be executed by a server, shell or OS. Blocked in every segment (``a.php.jpg``).
DEFAULT_BLOCKED_EXTENSIONS = frozenset({
    "exe", "dll", "com", "bat", "cmd", "msi", "scr", "ps1", "vbs", "jar", "sh", "bash", "so", "dylib", "app",
    "php", "php3", "php4", "php5", "phtml", "phar", "py", "pyc", "pl", "cgi", "rb", "jsp", "jspx", "asp", "aspx", "htaccess",
})
_RESERVED_WINDOWS = re.compile(r"^(con|prn|aux|nul|com[0-9]|lpt[0-9])$", re.IGNORECASE)
_UNSAFE_CHARS = re.compile(r"[^\w.\- ]", re.UNICODE)
MAX_FILENAME = 255


def safe_filename(name: object) -> str:
    """A display-safe version of a client-supplied filename (basename only, no control characters).

    Used for labels, never as a storage path: stored names are generated.
    """
    if not isinstance(name, str):
        raise FileValidationError("The filename is not valid.")
    if any(ord(c) < 32 or ord(c) == 127 for c in name):
        raise FileValidationError("The filename is not valid.")
    base = unicodedata.normalize("NFC", name.replace("\\", "/").rsplit("/", 1)[-1]).strip()
    base = _UNSAFE_CHARS.sub("_", base).replace(" ", "_").lstrip(".")
    stem, dot, ext = base.rpartition(".")
    if not dot:
        stem, ext = base, ""
    if not stem or _RESERVED_WINDOWS.match(stem):
        raise FileValidationError("The filename is not valid.")
    if len(base) > MAX_FILENAME:
        keep = MAX_FILENAME - len(ext) - 1 if ext else MAX_FILENAME
        base = stem[:keep] + (f".{ext}" if ext else "")
    return base


def extensions_of(filename: str) -> list[str]:
    """Every dot-separated extension part, lowercased: ``a.tar.GZ`` -> ``["tar", "gz"]``."""
    parts = filename.lower().split(".")[1:] if "." in filename.strip(".") else []
    return [p for p in parts if p]


def generate_filename(extension: str = "") -> str:
    """An unpredictable stored name: 128 random bits plus a validated extension."""
    extension = extension.lower().lstrip(".")
    if extension and not re.fullmatch(r"[a-z0-9]{1,16}", extension):
        raise FileValidationError("The file extension is not valid.")
    return secrets.token_hex(16) + (f".{extension}" if extension else "")


@dataclass(frozen=True)
class ValidationPolicy:
    max_size: int = 10_485_760
    allowed_extensions: frozenset[str] = frozenset()      # empty = any (except blocked)
    allowed_mime_types: frozenset[str] = frozenset()      # empty = any detected type
    blocked_extensions: frozenset[str] = field(default_factory=lambda: DEFAULT_BLOCKED_EXTENSIONS)
    allow_empty: bool = False

    @classmethod
    def from_settings(cls, settings: Any) -> "ValidationPolicy":
        return cls(
            max_size=settings.STORAGE_MAX_FILE_SIZE,
            allowed_extensions=frozenset(settings.storage_allowed_extensions),
            allowed_mime_types=frozenset(mimelib.canonical(m) for m in settings.storage_allowed_mime_types),
        )


@dataclass(frozen=True)
class ValidatedFile:
    filename: str      # sanitised display name
    extension: str     # last extension, lowercase, no dot ("" if none)
    mime_type: str     # detected from content
    size: int | None   # None for non-seekable streams (enforced while storing)


class FileValidator:
    def __init__(self, policy: ValidationPolicy | None = None) -> None:
        self.policy = policy or ValidationPolicy()

    def validate(self, content: Any, filename: str) -> ValidatedFile:
        """Validate ``content`` (bytes, str, seekable binary stream or UploadFile) claimed to be ``filename``."""
        policy = self.policy
        name = safe_filename(filename)
        parts = extensions_of(name)
        blocked = set(parts) & policy.blocked_extensions
        if blocked:
            raise FileValidationError("This file type is not allowed.")
        extension = parts[-1] if parts else ""
        if policy.allowed_extensions and extension not in policy.allowed_extensions:
            raise FileValidationError("This file extension is not allowed.")

        head, size = self._sample(content)
        if size is not None and size > policy.max_size:
            raise FileTooLargeError()
        if not head and not policy.allow_empty:
            raise FileValidationError("The file is empty.")

        detected = mimelib.detect(head, name)
        if detected in mimelib.EXECUTABLE_MIME_TYPES:
            raise FileValidationError("This file type is not allowed.")
        self._check_agreement(head, extension, name, detected)
        if policy.allowed_mime_types and detected not in policy.allowed_mime_types:
            raise FileValidationError("This file content type is not allowed.")
        return ValidatedFile(filename=name, extension=extension, mime_type=detected, size=size)

    @staticmethod
    def _check_agreement(head: bytes, extension: str, name: str, detected: str) -> None:
        """The extension's expected type must agree with what the bytes actually are."""
        if not head or not extension:
            return
        expected = mimelib.guess_from_name(name)
        if expected is None or expected == detected:
            return
        signature = mimelib.sniff(head)
        if mimelib.is_text_type(expected):
            if signature is not None or not mimelib.looks_like_text(head):
                raise FileValidationError("The file content does not match its extension.")
            return
        if expected.startswith(mimelib.ZIP_FAMILY_PREFIXES) and signature == "application/zip":
            return
        # a binary type we cannot verify by signature (e.g. .doc, .mp3 without ID3) is accepted only
        # when the content has no *conflicting* signature
        if signature is not None and signature != expected:
            raise FileValidationError("The file content does not match its extension.")
        if signature is None and expected in {t for _, t in mimelib._SIGNATURES} | {"image/webp", "video/mp4"}:
            raise FileValidationError("The file content does not match its extension.")

    @staticmethod
    def _sample(content: Any) -> tuple[bytes, int | None]:
        content = unwrap(content)
        if isinstance(content, str):
            content = content.encode("utf-8")
        if isinstance(content, (bytes, bytearray, memoryview)):
            data = bytes(content)
            return data[: mimelib.HEAD_SIZE], len(data)
        if not hasattr(content, "read"):
            raise FileValidationError("Unsupported file content type; pass bytes or a binary stream.")
        seekable = getattr(content, "seekable", lambda: False)()
        if not seekable:
            raise FileValidationError("Validation needs bytes or a seekable stream.")
        position = content.tell()
        head = content.read(mimelib.HEAD_SIZE)
        end = content.seek(0, os.SEEK_END)
        content.seek(position)
        if not isinstance(head, (bytes, bytearray)):
            raise FileValidationError("File streams must be opened in binary mode.")
        return bytes(head), end - position
