"""Content-based MIME detection (magic numbers) - no client-supplied value is ever trusted."""

import mimetypes

OCTET = "application/octet-stream"
HEAD_SIZE = 8192

_SIGNATURES: tuple[tuple[bytes, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
    (b"%PDF-", "application/pdf"),
    (b"PK\x03\x04", "application/zip"),
    (b"PK\x05\x06", "application/zip"),
    (b"\x1f\x8b", "application/gzip"),
    (b"7z\xbc\xaf\x27\x1c", "application/x-7z-compressed"),
    (b"Rar!\x1a\x07", "application/vnd.rar"),
    (b"ID3", "audio/mpeg"),
    (b"OggS", "application/ogg"),
    (b"MZ", "application/x-msdownload"),       # Windows executables
    (b"\x7fELF", "application/x-executable"),  # Linux executables
    (b"\xca\xfe\xba\xbe", "application/x-executable"),
)
#: Signature types that are executable code: never acceptable as uploads.
EXECUTABLE_MIME_TYPES = frozenset({"application/x-msdownload", "application/x-executable"})
#: Containers whose real type is decided by the extension (docx/xlsx/odt/... are zip files).
ZIP_FAMILY_PREFIXES = ("application/vnd.openxmlformats", "application/vnd.oasis", "application/epub", "application/zip")
_TEXT_EXTRA = {"application/json", "application/xml", "application/javascript", "application/x-yaml", "image/svg+xml"}
_ALIASES = {"image/jpg": "image/jpeg", "image/pjpeg": "image/jpeg", "audio/mp3": "audio/mpeg", "application/x-zip-compressed": "application/zip"}


def canonical(mime: str) -> str:
    mime = mime.lower().split(";")[0].strip()
    return _ALIASES.get(mime, mime)


def sniff(head: bytes) -> str | None:
    """MIME type from magic numbers, or ``None`` when the content has no known signature."""
    for magic, mime in _SIGNATURES:
        if head.startswith(magic):
            return mime
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "audio/wav"
    if head[4:8] == b"ftyp":
        return "video/mp4"
    return None


def looks_like_text(head: bytes) -> bool:
    if b"\x00" in head:
        return False
    try:
        head.decode("utf-8")
    except UnicodeDecodeError as exc:
        # a multi-byte character cut by the end of the sample is fine
        if exc.start < len(head) - 4:
            return False
    control = sum(1 for b in head if b < 9 or 13 < b < 32)
    return control <= max(1, len(head) // 100)


def guess_from_name(filename: str) -> str | None:
    mime, _ = mimetypes.guess_type(filename, strict=False)
    return canonical(mime) if mime else None


def is_text_type(mime: str) -> bool:
    return mime.startswith("text/") or mime in _TEXT_EXTRA or mime.endswith(("+xml", "+json"))


def detect(head: bytes, filename: str = "") -> str:
    """Best content-based type: a signature, else text (typed by extension), else octet-stream."""
    found = sniff(head)
    if found:
        if found == "application/zip":
            named = guess_from_name(filename) if filename else None
            if named and named.startswith(ZIP_FAMILY_PREFIXES):
                return named
        return found
    if head and looks_like_text(head):
        named = guess_from_name(filename) if filename else None
        return named if named and is_text_type(named) else "text/plain"
    return OCTET
