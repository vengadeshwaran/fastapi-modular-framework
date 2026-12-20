"""Driver contract.

A driver is a small *byte-level* backend: it stores ``bytes`` under fully
qualified string keys with an optional TTL. Prefixing, key validation, TTL
defaults, JSON serialization and ``remember()`` live in
:class:`~fastapi_modular_framework.cache.manager.CacheManager`, so every driver behaves the same.

Drivers receive keys that were already validated and prefixed, and TTLs that
are already validated (``None`` = no expiry, otherwise seconds > 0).
"""

from abc import ABC, abstractmethod


class CacheDriver(ABC):
    """Storage backend used by the cache manager."""

    #: Short name shown by ``cache:check`` (e.g. ``"memory"``).
    name: str = "driver"

    @abstractmethod
    def get(self, key: str) -> bytes | None:
        """Return the stored bytes, or ``None`` when missing or expired."""

    @abstractmethod
    def set(self, key: str, value: bytes, ttl: float | None) -> None:
        """Store ``value``; ``ttl`` is seconds or ``None`` for no expiry."""

    @abstractmethod
    def exists(self, key: str) -> bool:
        """Return whether a live (unexpired) entry exists."""

    @abstractmethod
    def delete(self, key: str) -> bool:
        """Remove the entry; return whether it existed."""

    @abstractmethod
    def clear(self, key_prefix: str) -> int:
        """Remove every entry whose key starts with ``key_prefix``; return the count.

        Must never touch keys outside the prefix (no ``FLUSHDB``).
        """

    @abstractmethod
    def increment(self, key: str, amount: int, ttl: float | None) -> int:
        """Atomically add ``amount`` to an integer entry and return the new value.

        A missing entry starts at 0. ``ttl`` is applied only when the entry has
        no expiry yet (i.e. on creation); an existing expiry is never extended.
        Raises :class:`~fastapi_modular_framework.cache.exceptions.InvalidCacheArgumentError` if the
        stored value is not an integer.
        """

    @abstractmethod
    def ping(self) -> None:
        """Verify the backend is usable; raise a ``CacheException`` if not."""

    @abstractmethod
    def close(self) -> None:
        """Release resources. Must be idempotent."""
