"""HTTP testing: a thin layer over FastAPI's own ``TestClient`` (httpx), not another client.

    client = HTTPTestClient(app)
    response = client.get_json("/api/v1/users")
    response = client.post_json("/api/v1/auth/login", {"email": "a@b.test", "password": "x"})
    client.with_token(token).get_json("/api/v1/users/me")
"""

from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

try:  # Starlette >= 1.10 builds its TestClient on httpx2; older versions use httpx. Use whichever it uses.
    import httpx2 as httpx
except ImportError:  # pragma: no cover - depends on the installed Starlette
    import httpx

DEFAULT_CLIENT = ("203.0.113.10", 50_000)  # documentation address (RFC 5737): never a real client


class HTTPTestClient(TestClient):
    """``TestClient`` plus JSON helpers and token handling."""

    __test__ = False

    def __init__(
        self,
        app: FastAPI,
        *,
        client_ip: str | None = None,
        token: str | None = None,
        headers: dict[str, str] | None = None,
        raise_server_exceptions: bool = True,
        **kwargs: Any,
    ) -> None:
        super().__init__(
            app,
            client=(client_ip, DEFAULT_CLIENT[1]) if client_ip else DEFAULT_CLIENT,
            raise_server_exceptions=raise_server_exceptions,
            headers={"Accept": "application/json", **(headers or {})},
            **kwargs,
        )
        self._test_app = app
        self._client_ip = client_ip
        if token:
            self.headers["Authorization"] = f"Bearer {token}"

    # -- identity ---------------------------------------------------------------------------
    def with_token(self, token: str, **kwargs: Any) -> "HTTPTestClient":
        """A *new* client (same application) sending ``token``; this client is unchanged."""
        return HTTPTestClient(self._test_app, client_ip=self._client_ip, token=token, **kwargs)

    def unauthenticated(self) -> "HTTPTestClient":
        return HTTPTestClient(self._test_app, client_ip=self._client_ip)

    def from_ip(self, ip: str) -> "HTTPTestClient":
        """Same credentials, different peer address (rate limiting, trusted proxies)."""
        clone = HTTPTestClient(self._test_app, client_ip=ip)
        clone.headers.update({k: v for k, v in self.headers.items() if k.lower() == "authorization"})
        return clone

    # -- JSON helpers: same signature as httpx, JSON body as the second argument -----------------
    def get_json(self, url: str, **kwargs: Any) -> httpx.Response:
        return self.get(url, **kwargs)

    def post_json(self, url: str, json: Any = None, **kwargs: Any) -> httpx.Response:
        return self.post(url, json=json, **kwargs)

    def put_json(self, url: str, json: Any = None, **kwargs: Any) -> httpx.Response:
        return self.put(url, json=json, **kwargs)

    def patch_json(self, url: str, json: Any = None, **kwargs: Any) -> httpx.Response:
        return self.patch(url, json=json, **kwargs)

    def delete_json(self, url: str, **kwargs: Any) -> httpx.Response:
        return self.delete(url, **kwargs)
