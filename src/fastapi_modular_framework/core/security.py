"""Password hashing, JWT token creation/validation, and token hashing utilities.

``argon2`` and ``jwt`` belong to the optional ``auth`` extra, so they are imported when first used, not when this
module is imported: the bundled migration chain (which includes the users migrations) imports this module, and
must run in projects that never installed the authentication packages (it only hashes when plaintext
passwords exist).
"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import hashlib
import hmac
import threading
from typing import Any
from uuid import uuid4

from fastapi_modular_framework.core.config import Settings, settings

ARGON2ID_PREFIX = "$argon2id$"
ACCESS_TOKEN_TYPE = "access"
REFRESH_TOKEN_TYPE = "refresh"


def _default_settings() -> Settings:
    """Process-wide settings, looked up at call time (never captured)."""
    return globals()["settings"]


class TokenError(Exception):
    """Base exception for JWT validation errors."""


class ExpiredTokenError(TokenError):
    """Raised when a JWT has expired."""


class InvalidTokenError(TokenError):
    """Raised when a JWT is malformed, has wrong type, or fails signature check."""


@dataclass
class PasswordHasherService:
    """An Argon2id hasher plus the semaphore bounding how many run at once (one per parameter set, per process)."""

    ph: Any
    slots: threading.BoundedSemaphore
    limit: int

    def hash(self, password: str) -> str:
        with self.slots:  # released on any exit, including exceptions
            return str(self.ph.hash(password))

    def verify(self, password_hash: str, password: str) -> bool:
        with self.slots:
            return bool(self.ph.verify(password_hash, password))

    def needs_rehash(self, password_hash: str) -> bool:
        return bool(self.ph.check_needs_rehash(password_hash))  # parses the hash only: no memory-hard work


@lru_cache(maxsize=32)
def _hasher_for(time_cost: int, memory_cost: int, parallelism: int, concurrency: int) -> PasswordHasherService:
    from argon2 import PasswordHasher, Type

    ph = PasswordHasher(type=Type.ID, time_cost=time_cost, memory_cost=memory_cost, parallelism=parallelism)
    return PasswordHasherService(ph, threading.BoundedSemaphore(concurrency), concurrency)


def password_hasher(settings: Settings | None = None) -> PasswordHasherService:
    """The hasher for ``settings`` (the process-wide settings when omitted). Cached by parameters, never by secret."""
    s = settings or _default_settings()
    return _hasher_for(s.ARGON2_TIME_COST, s.ARGON2_MEMORY_COST, s.ARGON2_PARALLELISM, s.PASSWORD_HASH_MAX_CONCURRENCY)


def is_argon2id_hash(value: str) -> bool:
    """Return True if value is a valid encoded Argon2id hash."""
    if not isinstance(value, str) or not value.startswith(ARGON2ID_PREFIX):
        return False
    from argon2 import Type, extract_parameters
    from argon2.exceptions import InvalidHashError

    try:
        return extract_parameters(value).type == Type.ID
    except InvalidHashError:
        return False


def hash_password(password: str, *, settings: Settings | None = None) -> str:
    """Hash a plaintext password using Argon2id with a unique random salt."""
    if not password:
        raise ValueError("Password must not be empty.")
    return password_hasher(settings).hash(password)


def verify_password(plain_password: str, password_hash: str, *, settings: Settings | None = None) -> bool:
    """Verify a plaintext password against a stored Argon2id hash."""
    if not plain_password or not password_hash:
        return False
    from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

    try:
        return password_hasher(settings).verify(password_hash, plain_password)
    except (VerifyMismatchError, InvalidHashError, VerificationError):
        return False


def password_needs_rehash(password_hash: str, *, settings: Settings | None = None) -> bool:
    """True when ``password_hash`` was made with weaker/different parameters than ``settings`` asks for."""
    from argon2.exceptions import InvalidHashError

    try:
        return password_hasher(settings).needs_rehash(password_hash)
    except InvalidHashError:
        return False


@lru_cache(maxsize=32)
def _dummy_hash_for(time_cost: int, memory_cost: int, parallelism: int, concurrency: int) -> str:
    return _hasher_for(time_cost, memory_cost, parallelism, concurrency).hash("dummy-password-for-constant-cost-login")


def dummy_password_hash(*, settings: Settings | None = None) -> str:
    """A fixed Argon2id hash (made with ``settings``' parameters) of a password nobody knows.

    Login verifies against it when the e-mail is unknown so that unknown and wrong-password attempts cost the same.
    """
    s = settings or _default_settings()
    return _dummy_hash_for(s.ARGON2_TIME_COST, s.ARGON2_MEMORY_COST, s.ARGON2_PARALLELISM, s.PASSWORD_HASH_MAX_CONCURRENCY)


def credential_version(password_hash: str, email: str, *, settings: Settings | None = None) -> str:
    """A keyed fingerprint of the credentials an access token was issued for (claim ``cv``).

    It changes whenever the stored password hash or the e-mail address changes, so access tokens issued before a
    password/e-mail change stop working immediately, without a schema change: the user row is loaded on every request
    anyway. Keyed with the JWT secret (HMAC), so it reveals nothing about the hash or the address.
    """
    s = settings or _default_settings()
    key = hmac.new(s.JWT_SECRET_KEY.get_secret_value().encode(), b"fastapi-framework/credential-version/v1", hashlib.sha256).digest()
    material = f"{password_hash}\0{email.strip().lower()}".encode()
    return hmac.new(key, material, hashlib.sha256).hexdigest()[:32]


def hash_token(token: str) -> str:
    """Return a SHA-256 hex digest of a token for safe database storage."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_access_token(
    subject: int | str,
    expires_delta: timedelta | None = None,
    *,
    settings: Settings | None = None,
    credential_version: str | None = None,
) -> str:
    """Create a signed JWT access token (``credential_version`` is stored as the ``cv`` claim when given).

    ``settings`` selects the application whose secret/algorithm/lifetime is used;
    omitted, the process-wide settings are used (backward compatible).
    """
    import jwt

    settings = settings or _default_settings()
    now = datetime.now(timezone.utc)
    expire = now + (
        expires_delta
        if expires_delta is not None
        else timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    )
    payload: dict[str, Any] = {
        "sub": str(subject),
        "type": ACCESS_TOKEN_TYPE,
        "iat": now,
        "exp": expire,
    }
    if credential_version is not None:
        payload["cv"] = credential_version
    return jwt.encode(
        payload,
        settings.JWT_SECRET_KEY.get_secret_value(),
        algorithm=settings.JWT_ALGORITHM,
    )


def create_refresh_token(
    subject: int | str,
    jti: str | None = None,
    expires_delta: timedelta | None = None,
    *,
    settings: Settings | None = None,
) -> tuple[str, str, datetime]:
    """Create a signed JWT refresh token, returning (token, jti, expires_at)."""
    import jwt

    settings = settings or _default_settings()
    now = datetime.now(timezone.utc)
    expire = now + (
        expires_delta
        if expires_delta is not None
        else timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)
    )
    token_jti = jti or str(uuid4())
    payload: dict[str, Any] = {
        "sub": str(subject),
        "type": REFRESH_TOKEN_TYPE,
        "jti": token_jti,
        "iat": now,
        "exp": expire,
    }
    encoded = jwt.encode(
        payload,
        settings.JWT_SECRET_KEY.get_secret_value(),
        algorithm=settings.JWT_ALGORITHM,
    )
    return encoded, token_jti, expire


def decode_token(
    token: str, expected_type: str, *, settings: Settings | None = None
) -> dict[str, Any]:
    """Decode and validate a JWT, enforcing algorithm, expiration, and token type.

    Pass the application's ``settings`` so a token is only valid for the application
    that issued it; omitted, the process-wide settings are used.
    """
    import jwt
    from jwt import ExpiredSignatureError, InvalidTokenError as PyJWTInvalidTokenError

    settings = settings or _default_settings()
    try:
        payload = jwt.decode(
            token,
            settings.JWT_SECRET_KEY.get_secret_value(),
            algorithms=[settings.JWT_ALGORITHM],
            options={"require": ["sub", "type", "iat", "exp"]},
        )
    except ExpiredSignatureError as exc:
        raise ExpiredTokenError("Token has expired.") from exc
    except PyJWTInvalidTokenError as exc:
        raise InvalidTokenError("Invalid authentication token.") from exc

    if payload.get("type") != expected_type:
        raise InvalidTokenError("Unexpected token type.")

    return payload
