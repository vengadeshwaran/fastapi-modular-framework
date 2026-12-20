"""Safety guards for the Docker integration gate (STEP 9 Phase 3.6).

Nothing here talks to Docker or a database. The rule: a gate test may connect **only** to a container the current run created, on
a host port Docker assigned to that container, with a database and role this run generated (``fmf_test_`` prefix). The developer's
PostgreSQL (``localhost:5432``) can never satisfy these conditions.
"""

from __future__ import annotations

import os
import re
import secrets

PREFIX = "fmf_test_"
LABEL = "fmf_test"
FORBIDDEN_PORTS = frozenset({5432})
LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost"})
_URL = re.compile(r"""\b[a-z][a-z0-9+.\-]*://[^\s'"<>]+""", re.IGNORECASE)
_SCRUB_PREFIXES = ("DATABASE_", "PG", "TEST_POSTGRES", "POSTGRES_", "SQLALCHEMY_")


class UnsafeTargetError(RuntimeError):
    """A connection target is not a disposable container of this run."""


def new_run_id() -> str:
    return secrets.token_hex(6)


def generate_secret() -> str:
    return secrets.token_hex(16)


def assert_disposable_target(host: str, port: int, database: str, user: str, *, owned_ports: set[int] | frozenset[int], admin_console: bool = False) -> None:
    """Refuse anything that is not ``127.0.0.1:<port this run published>`` with ``fmf_test_`` names."""
    if host not in LOCAL_HOSTS:
        raise UnsafeTargetError(f"refusing host {host!r}: only 127.0.0.1/localhost containers of this run are allowed")
    if port in FORBIDDEN_PORTS:
        raise UnsafeTargetError(f"refusing port {port}: the default PostgreSQL port is never a test target")
    if port not in owned_ports:
        raise UnsafeTargetError(f"refusing port {port}: it was not published by a container of this run")
    if not user.startswith(PREFIX):
        raise UnsafeTargetError("refusing a role without the fmf_test_ prefix")
    if not (database.startswith(PREFIX) or (admin_console and database == "pgbouncer")):
        raise UnsafeTargetError("refusing a database without the fmf_test_ prefix")


class Redactor:
    """Replaces the run's secrets and any connection URL in text that may be shown or stored."""

    def __init__(self, secrets_: list[str] | None = None) -> None:
        self._secrets = [s for s in (secrets_ or []) if s]

    def add(self, *values: str) -> None:
        self._secrets.extend(v for v in values if v)

    def __call__(self, text: str) -> str:
        text = _URL.sub("<url>", text)  # URLs first: a replaced secret would otherwise cut the URL pattern short
        for secret in sorted(self._secrets, key=len, reverse=True):
            text = text.replace(secret, "<redacted>")
        return text


def scrubbed_environment(base: dict[str, str] | None = None) -> dict[str, str]:
    """A copy of the environment without any database/PostgreSQL variable of the developer."""
    source = dict(os.environ if base is None else base)
    env = {k: v for k, v in source.items() if not k.upper().startswith(_SCRUB_PREFIXES)}
    env["PGPASSFILE"] = os.devnull
    env["PGSERVICEFILE"] = os.devnull
    return env
