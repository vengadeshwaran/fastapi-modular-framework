"""Who is making this request? One place decides, and it never trusts the client.

Identity kinds (they become part of the bucket key: ``<prefix>:rate_limit:<policy>:<kind>:<id>``):

``user``    the ``sub`` of a *verified* access token (signature, expiry and type are checked with the
            application's own JWT settings). The token itself is never stored or logged. A forged,
            expired or malformed token is simply "anonymous" and gets the client's IP bucket.
``ip``      the client address (see below); IPv6 clients are bucketed by their /64 so rotating the
            lower 64 bits cannot mint endless fresh buckets.
``custom``  your own identifier (an API key id, a tenant...), always hashed, so no raw credential or
            unbounded string ever becomes a key.

Client IP and proxies
---------------------
The socket peer address is the client **unless** that peer is in ``RATE_LIMIT_TRUSTED_PROXIES``.
Only then is ``X-Forwarded-For`` read, from the right: trusted proxies are skipped and the first
untrusted address is the client. Everything to its left is attacker-controlled and ignored, so a
client cannot choose its own identity by sending the header. Without trusted proxies the header is
never read. A malformed header falls back to the peer address.
"""

import hashlib
import hmac
import ipaddress
import re
from dataclasses import dataclass
from typing import Any

import jwt

from fastapi_modular_framework.rate_limiting.policies import RateLimitPolicy

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
_MAX_XFF_LENGTH = 1024
_MAX_HOPS = 20
_ROUTE_SAFE = re.compile(r"[^A-Za-z0-9/_\-{}.:]")


@dataclass(frozen=True)
class Identity:
    kind: str   # "user" | "ip" | "custom"
    value: str  # already safe to embed in a key

    @property
    def key_part(self) -> str:
        return f"{self.kind}:{self.value}"


class KeyResolver:
    def __init__(
        self,
        *,
        trusted_proxies: list[str] | None = None,
        jwt_secret: str,
        jwt_algorithm: str = "HS256",
        hash_identifiers: bool = False,
    ) -> None:
        self._trusted = [ipaddress.ip_network(p, strict=False) for p in trusted_proxies or []]
        self._secret = jwt_secret
        self._algorithm = jwt_algorithm
        self._hash_all = hash_identifiers
        # purpose-bound hashing key: identifiers cannot be reversed or compared with other systems' hashes
        self._hash_key = hmac.new(jwt_secret.encode(), b"fastapi-framework/rate-limit-keys/v1", hashlib.sha256).digest()

    def __repr__(self) -> str:
        return f"KeyResolver(trusted_proxies={len(self._trusted)})"

    # -- hashing / normalisation ---------------------------------------------------------------
    def _digest(self, value: str) -> str:
        return hmac.new(self._hash_key, value.encode("utf-8", "replace"), hashlib.sha256).hexdigest()[:32]

    def digest(self, value: str) -> str:
        """The keyed, truncated digest used wherever a client-supplied identifier becomes part of a bucket key."""
        return self._digest(value)

    def route_part(self, route: str) -> str:
        """A bounded, safe string for a route *template* (``/users/{id}``), hashed when unusual."""
        cleaned = _ROUTE_SAFE.sub("", route)[:200]
        return cleaned if cleaned == route and len(route) <= 64 else self._digest(route)

    # -- client address ------------------------------------------------------------------------
    def _is_trusted(self, address: IPAddress) -> bool:
        return any(address in network for network in self._trusted)

    @staticmethod
    def _parse(value: str) -> IPAddress | None:
        try:
            parsed = ipaddress.ip_address(value.strip().strip("[]"))
        except ValueError:
            return None
        if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped:
            return parsed.ipv4_mapped
        return parsed

    def client_ip(self, scope: dict[str, Any]) -> IPAddress | None:
        client = scope.get("client")
        peer = self._parse(client[0]) if client and client[0] else None
        if peer is None or not self._trusted or not self._is_trusted(peer):
            return peer
        raw = b", ".join(v for k, v in scope.get("headers", ()) if k.lower() == b"x-forwarded-for")
        if not raw or len(raw) > _MAX_XFF_LENGTH:
            return peer
        hops = raw.decode("latin-1").split(",")
        if len(hops) > _MAX_HOPS:
            return peer
        for hop in reversed(hops):
            address = self._parse(hop)
            if address is None:
                return peer  # malformed chain: do not guess
            if not self._is_trusted(address):
                return address
        return peer  # every hop was a trusted proxy

    def _ip_identity(self, scope: dict[str, Any]) -> Identity:
        address = self.client_ip(scope)
        if address is None:
            return Identity("ip", "unknown")
        if isinstance(address, ipaddress.IPv6Address):
            address = ipaddress.ip_network(f"{address}/64", strict=False).network_address  # type: ignore[assignment]
            text = f"{address}/64"
        else:
            text = str(address)
        return Identity("ip", self._digest(text) if self._hash_all else text.replace(":", "-"))

    # -- authenticated user --------------------------------------------------------------------
    def user_id(self, scope: dict[str, Any]) -> int | None:
        header = next((v for k, v in scope.get("headers", ()) if k.lower() == b"authorization"), b"")
        scheme, _, token = header.decode("latin-1").partition(" ")
        if scheme.lower() != "bearer" or not token or len(token) > 4096:
            return None
        try:
            payload = jwt.decode(
                token.strip(), self._secret, algorithms=[self._algorithm], options={"require": ["sub", "type", "iat", "exp"]}
            )
            if payload.get("type") != "access":
                return None
            user_id = int(payload["sub"])
        except (jwt.PyJWTError, ValueError, TypeError, KeyError):
            return None
        return user_id if 0 < user_id < 2**63 else None

    # -- public --------------------------------------------------------------------------------
    def resolve(self, scope: dict[str, Any], policy: RateLimitPolicy, request: Any = None) -> Identity:
        """The identity ``policy`` limits for this request. Always returns one (never "unlimited")."""
        if policy.by == "custom" and policy.identifier is not None:
            custom = policy.identifier(request)
            if isinstance(custom, str) and custom:
                return Identity("custom", self._digest(custom))
            # no identifier available: fall through to the IP bucket instead of skipping the limit
        if policy.by == "user":
            user_id = self.user_id(scope)
            if user_id is not None:
                return Identity("user", self._digest(str(user_id)) if self._hash_all else str(user_id))
        return self._ip_identity(scope)
