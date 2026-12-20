"""HMAC-signed, expiring URLs for private files.

The signature covers the disk, the normalised path and the expiry, so a link cannot be reused
for another file, another disk or after it expires. Generating a link is not authorisation by
itself: your endpoint decides who may *ask* for a link.
"""

import hashlib
import hmac
import time
from collections.abc import Callable
from urllib.parse import urlencode

from fastapi_modular_framework.storage.exceptions import InvalidPathError, SignedUrlError, StorageConfigurationError
from fastapi_modular_framework.storage.paths import normalize_path

MAX_TTL = 7 * 24 * 3600


class UrlSigner:
    def __init__(self, key: bytes, *, clock: Callable[[], float] = time.time) -> None:
        if len(key) < 16:
            raise StorageConfigurationError("The storage signing key is too short.")
        self._key = key
        self._clock = clock

    def __repr__(self) -> str:
        return "UrlSigner()"

    def _mac(self, disk: str, path: str, expires: int) -> str:
        message = f"{disk}\n{path}\n{expires}".encode()
        return hmac.new(self._key, message, hashlib.sha256).hexdigest()

    def query(self, disk: str, path: str, expires_in: int) -> str:
        """The ``path=...&expires=...&signature=...`` query string for a link valid ``expires_in`` seconds."""
        if not isinstance(expires_in, int) or isinstance(expires_in, bool) or not 1 <= expires_in <= MAX_TTL:
            raise StorageConfigurationError(f"expires_in must be between 1 and {MAX_TTL} seconds.")
        path = normalize_path(path)
        expires = int(self._clock()) + expires_in
        return urlencode({"path": path, "expires": expires, "signature": self._mac(disk, path, expires)})

    def verify(self, disk: str, path: str, expires: object, signature: object) -> str:
        """Return the normalised path if the link is genuine and unexpired; else raise :class:`SignedUrlError`."""
        try:
            normalized = normalize_path(path)
            expires_at = int(str(expires))
        except (InvalidPathError, ValueError):
            raise SignedUrlError() from None
        expected = self._mac(disk, normalized, expires_at)
        if not isinstance(signature, str) or not hmac.compare_digest(expected, signature):
            raise SignedUrlError()
        if self._clock() >= expires_at:
            raise SignedUrlError()
        return normalized


def derive_key(signing_key: str, jwt_secret: str) -> bytes:
    """The configured key, or a purpose-bound key derived from the JWT secret (never the secret itself)."""
    if signing_key:
        return signing_key.encode()
    return hmac.new(jwt_secret.encode(), b"fastapi-framework/storage-signing/v1", hashlib.sha256).digest()
