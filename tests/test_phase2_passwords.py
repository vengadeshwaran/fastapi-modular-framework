"""STEP 9 Phase 2 - tasks 2.4 (e-mail normalisation), 2.5 (constant-cost login), 2.6 (password policy,
configurable Argon2 + rehash) and 2.9 (bounded hashing concurrency)."""

from collections.abc import Iterator
import logging
import statistics
import threading
import time

from argon2 import PasswordHasher, Type, extract_parameters
from fastapi import FastAPI
import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from fastapi_modular_framework.core import security
from fastapi_modular_framework.core.config import Settings
from fastapi_modular_framework.core.password_policy import PASSWORD_MIN_LENGTH, validate_password
from fastapi_modular_framework.models.user import User
from fastapi_modular_framework.testing.application import close_test_application, create_test_application
from fastapi_modular_framework.testing.authentication import AuthHelper, bearer
from fastapi_modular_framework.testing.http import HTTPTestClient

MODULES = ["core", "database", "auth"]
GOOD = "alllowercaseletters"  # 19 chars, no digit/upper: valid under the new policy
AUTH = "/api/v1/auth"
USERS = "/api/v1/users"


@pytest.fixture
def app() -> Iterator[FastAPI]:
    application = create_test_application(FRAMEWORK_MODULES=MODULES)
    yield application
    close_test_application(application)


def register(client: HTTPTestClient, email: str = "alice@example.com", password: str = GOOD, confirm: str | None = None):
    return client.post(
        f"{AUTH}/register",
        json={"name": "Alice", "email": email, "password": password, "confirm_password": confirm or password},
    )


def login(client: HTTPTestClient, email: str = "alice@example.com", password: str = GOOD):
    return client.post(f"{AUTH}/login", json={"email": email, "password": password})


def rows(app: FastAPI) -> list[User]:
    with app.state.container.resolve(sessionmaker)() as session:
        return list(session.execute(select(User).order_by(User.id)).scalars())


# == 2.6 policy ==============================================================================
def test_policy_constants_and_function() -> None:
    assert PASSWORD_MIN_LENGTH == 10
    assert validate_password("0123456789") == "0123456789"  # no composition rules
    assert validate_password(GOOD) == GOOD
    for bad in ("123456789", "", "          ", "a" * 256):
        with pytest.raises(ValueError):
            validate_password(bad)


def test_register_enforces_the_policy_without_composition_rules(app: FastAPI) -> None:
    client = HTTPTestClient(app)
    assert register(client, "a@example.com", "short1A").status_code == 422
    assert register(client, "b@example.com", "123456789").status_code == 422  # 9 characters
    assert register(client, "c@example.com", "          ").status_code == 422
    assert register(client, "d@example.com", GOOD).status_code == 201
    assert register(client, "e@example.com", "UPPERCASEONLYPASS").status_code == 201


def test_admin_create_and_update_enforce_the_policy(app: FastAPI) -> None:
    helper = AuthHelper(app)
    root = helper.client("super_admin")
    short = root.post(USERS, json={"name": "N", "email": "n@example.com", "password": "123456789"})
    assert short.status_code == 422
    ok = root.post(USERS, json={"name": "N", "email": "n@example.com", "password": GOOD})
    assert ok.status_code == 201
    uid = ok.json()["id"]
    assert root.put(f"{USERS}/{uid}", json={"password": "123456789"}).status_code == 422
    assert root.put(f"{USERS}/{uid}", json={"password": GOOD + "2"}).status_code == 200


def test_self_service_password_change_enforces_the_policy(app: FastAPI) -> None:
    client = helper_client = AuthHelper(app).client("user")
    uid = helper_client.user.id  # type: ignore[attr-defined]
    assert client.put(f"{USERS}/{uid}", json={"password": "short"}).status_code == 422


def test_bootstrap_enforces_the_policy(app: FastAPI) -> None:
    from fastapi_modular_framework.scripts.bootstrap_super_admin import bootstrap_super_admin

    with app.state.container.resolve(sessionmaker)() as session:
        with pytest.raises(ValueError):
            bootstrap_super_admin(session, name="Root", email="root@example.com", password="123456789")
        user = bootstrap_super_admin(session, name="Root", email="root@example.com", password="1234567890")
        assert user.id


def test_login_still_accepts_short_legacy_passwords(app: FastAPI) -> None:
    """Existing users are never forced to change: LoginRequest has no length rule beyond non-empty."""
    helper = AuthHelper(app)
    helper.user("user", email="legacy@example.com", password="abc12")
    assert login(HTTPTestClient(app), "legacy@example.com", "abc12").status_code == 200


# == 2.6 Argon2 parameters and rehash ========================================================
OLD = PasswordHasher(time_cost=1, memory_cost=8192, parallelism=1, type=Type.ID)


def set_hash(app: FastAPI, email: str, value: str) -> None:
    with app.state.container.resolve(sessionmaker)() as session:
        session.execute(User.__table__.update().where(User.email == email).values(password_hash=value))
        session.commit()


def stored_hash(app: FastAPI, email: str) -> str:
    return next(u.password_hash for u in rows(app) if u.email == email)


def test_settings_expose_validated_argon2_parameters() -> None:
    settings = Settings(_env_file=None, ENVIRONMENT="testing")  # type: ignore[arg-type]
    assert (settings.ARGON2_TIME_COST, settings.ARGON2_MEMORY_COST, settings.ARGON2_PARALLELISM) == (3, 65536, 4)
    for bad in ({"ARGON2_TIME_COST": 0}, {"ARGON2_MEMORY_COST": 8}, {"ARGON2_PARALLELISM": 0}, {"PASSWORD_HASH_MAX_CONCURRENCY": 0}):
        with pytest.raises(ValueError):
            Settings(_env_file=None, ENVIRONMENT="testing", **bad)  # type: ignore[arg-type]


def test_old_hash_still_authenticates_and_is_upgraded_on_login(app: FastAPI) -> None:
    AuthHelper(app).user("user", email="old@example.com", password=GOOD)
    set_hash(app, "old@example.com", OLD.hash(GOOD))
    before = stored_hash(app, "old@example.com")
    assert extract_parameters(before).time_cost == 1

    response = login(HTTPTestClient(app), "old@example.com", GOOD)
    assert response.status_code == 200  # not forced to reset
    after = stored_hash(app, "old@example.com")
    assert after != before and after.startswith("$argon2id$")
    params = extract_parameters(after)
    assert (params.time_cost, params.memory_cost, params.parallelism) == (3, 65536, 4)
    assert login(HTTPTestClient(app), "old@example.com", GOOD).status_code == 200  # the new hash works


def test_rehash_follows_changed_configuration() -> None:
    application = create_test_application(FRAMEWORK_MODULES=MODULES, ARGON2_TIME_COST=4, ARGON2_MEMORY_COST=16384, ARGON2_PARALLELISM=2)
    try:
        AuthHelper(application).user("user", email="c@example.com", password=GOOD)
        assert login(HTTPTestClient(application), "c@example.com", GOOD).status_code == 200
        params = extract_parameters(stored_hash(application, "c@example.com"))
        assert (params.time_cost, params.memory_cost, params.parallelism) == (4, 16384, 2)
    finally:
        close_test_application(application)


def test_no_rehash_when_parameters_match_and_wrong_password_never_rehashes(app: FastAPI) -> None:
    AuthHelper(app).user("user", email="same@example.com", password=GOOD)
    set_hash(app, "same@example.com", OLD.hash(GOOD))
    before = stored_hash(app, "same@example.com")
    assert login(HTTPTestClient(app), "same@example.com", "wrong-password-1").status_code == 401
    assert stored_hash(app, "same@example.com") == before  # only a *successful* verification rehashes


def test_rehash_does_not_revoke_the_users_sessions(app: FastAPI) -> None:
    client = HTTPTestClient(app)
    assert register(client).status_code == 201
    first = login(client).json()
    set_hash(app, "alice@example.com", OLD.hash(GOOD))
    assert login(client).status_code == 200  # triggers the rehash
    assert client.post(f"{AUTH}/refresh", json={"refresh_token": first["refresh_token"]}).status_code == 200


def test_hashes_are_never_logged_or_returned(app: FastAPI, caplog: pytest.LogCaptureFixture) -> None:
    client = HTTPTestClient(app)
    with caplog.at_level(logging.DEBUG):
        register(client)
        response = login(client)
    assert "$argon2" not in caplog.text and GOOD not in caplog.text
    assert "$argon2" not in response.text


# == 2.4 e-mail normalisation ================================================================
def test_registration_normalises_case_and_whitespace(app: FastAPI) -> None:
    client = HTTPTestClient(app)
    assert register(client, "  Alice@Example.COM  ").status_code == 201
    assert [u.email for u in rows(app)] == ["alice@example.com"]
    assert register(client, "alice@example.com").status_code == 409
    assert register(client, "ALICE@example.com").status_code == 409


def test_login_is_case_and_whitespace_insensitive(app: FastAPI) -> None:
    client = HTTPTestClient(app)
    register(client, "alice@example.com")
    for variant in ("ALICE@EXAMPLE.COM", "Alice@example.com", "  alice@example.com "):
        assert login(client, variant).status_code == 200, variant


def test_admin_create_and_update_normalise_the_address(app: FastAPI) -> None:
    root = AuthHelper(app).client("super_admin")
    created = root.post(USERS, json={"name": "B", "email": " Bob@Example.com ", "password": GOOD})
    assert created.status_code == 201 and created.json()["email"] == "bob@example.com"
    assert root.post(USERS, json={"name": "B2", "email": "BOB@example.com", "password": GOOD}).status_code == 409
    updated = root.put(f"{USERS}/{created.json()['id']}", json={"email": "Robert@Example.com"})
    assert updated.status_code == 200 and updated.json()["email"] == "robert@example.com"


def test_bootstrap_is_idempotent_across_casing(app: FastAPI) -> None:
    from fastapi_modular_framework.scripts.bootstrap_super_admin import bootstrap_super_admin

    with app.state.container.resolve(sessionmaker)() as session:
        first = bootstrap_super_admin(session, name="Root", email="Root@Example.com", password=GOOD)
        second = bootstrap_super_admin(session, name="Root", email="  ROOT@example.com", password=GOOD)
        assert first.id == second.id
        assert session.execute(select(func.count()).select_from(User)).scalar_one() == 1
        assert first.email == "root@example.com"


def test_legacy_mixed_case_rows_remain_reachable(app: FastAPI) -> None:
    """Rows stored before normalisation (mixed case) must still be able to log in."""
    AuthHelper(app).user("user", email="Legacy@Example.com", password=GOOD)
    client = HTTPTestClient(app)
    for variant in ("legacy@example.com", "Legacy@Example.com", "LEGACY@EXAMPLE.COM"):
        assert login(client, variant).status_code == 200, variant


def test_legacy_case_collisions_do_not_crash_login(app: FastAPI) -> None:
    helper = AuthHelper(app)
    helper.user("user", email="Dup@Example.com", password=GOOD)
    helper.user("user", email="dup@example.com", password=GOOD)
    assert login(HTTPTestClient(app), "DUP@example.com").status_code == 200  # deterministic, never a 500
    assert register(HTTPTestClient(app), "dup@example.com").status_code == 409


# == 2.5 constant-cost login =================================================================
def test_unknown_and_wrong_password_answers_are_identical(app: FastAPI) -> None:
    client = HTTPTestClient(app)
    register(client)
    wrong = login(client, "alice@example.com", "not-the-password")
    ghost = login(client, "ghost@example.com", "not-the-password")
    assert wrong.status_code == ghost.status_code == 401
    assert wrong.json() == ghost.json()
    assert wrong.headers["www-authenticate"] == ghost.headers["www-authenticate"]


def test_unknown_email_is_verified_against_a_dummy_argon2_hash(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi_modular_framework.services import auth_service

    seen: list[str] = []
    real = auth_service.verify_password

    def spy(plain: str, hashed: str, **kwargs):
        seen.append(hashed)
        return real(plain, hashed, **kwargs)

    monkeypatch.setattr(auth_service, "verify_password", spy)
    assert login(HTTPTestClient(app), "ghost@example.com", "whatever-pass").status_code == 401
    assert len(seen) == 1 and seen[0].startswith("$argon2id$")


def test_dummy_hash_follows_the_configured_parameters() -> None:
    cheap = Settings(_env_file=None, ENVIRONMENT="testing", ARGON2_TIME_COST=1, ARGON2_MEMORY_COST=8192, ARGON2_PARALLELISM=1)  # type: ignore[arg-type]
    params = extract_parameters(security.dummy_password_hash(settings=cheap))
    assert (params.time_cost, params.memory_cost, params.parallelism) == (1, 8192, 1)


def test_login_cost_does_not_reveal_whether_the_account_exists(app: FastAPI) -> None:
    """Relative, not absolute: before the fix an unknown address was ~10x faster than an existing one."""
    client = HTTPTestClient(app)
    register(client)

    def median(email: str) -> float:
        samples = []
        for _ in range(7):
            start = time.perf_counter()
            login(client, email, "wrong-password-0")
            samples.append(time.perf_counter() - start)
        return statistics.median(samples)

    login(client, "warm@example.com", "x")  # warm the hasher caches
    known, unknown = median("alice@example.com"), median("ghost@example.com")
    assert unknown > known * 0.4, (known, unknown)


def test_authentication_failures_do_not_log_credentials(app: FastAPI, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):
        login(HTTPTestClient(app), "ghost@example.com", "Sup3r-secret-attempt")
    assert "Sup3r-secret-attempt" not in caplog.text and "ghost@example.com" not in caplog.text


# == 2.9 bounded concurrency =================================================================
class Probe:
    """Replaces the underlying Argon2 object and records how many calls overlap."""

    def __init__(self, delay: float = 0.03, fail_first: bool = False) -> None:
        self.delay, self.fail_first = delay, fail_first
        self.lock = threading.Lock()
        self.active = self.peak = self.calls = 0

    def _enter(self) -> None:
        with self.lock:
            self.active += 1
            self.calls += 1
            self.peak = max(self.peak, self.active)

    def _leave(self) -> None:
        with self.lock:
            self.active -= 1

    def hash(self, password: str) -> str:
        self._enter()
        try:
            if self.fail_first and self.calls == 1:
                raise RuntimeError("boom")
            time.sleep(self.delay)
            return "$argon2id$probe"
        finally:
            self._leave()

    def verify(self, hashed: str, password: str) -> bool:
        self._enter()
        try:
            time.sleep(self.delay)
            return True
        finally:
            self._leave()

    def check_needs_rehash(self, hashed: str) -> bool:
        return False


def hammer(fn, workers: int = 16) -> None:
    threads = [threading.Thread(target=fn) for _ in range(workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20)
    assert not any(t.is_alive() for t in threads)  # no deadlock


@pytest.mark.parametrize("limit", [1, 2, 3])
def test_hash_and_verify_never_exceed_the_configured_concurrency(limit: int) -> None:
    settings = Settings(_env_file=None, ENVIRONMENT="testing", PASSWORD_HASH_MAX_CONCURRENCY=limit, ARGON2_MEMORY_COST=8192 + limit)  # type: ignore[arg-type]
    probe = Probe()
    security.password_hasher(settings).ph = probe  # type: ignore[assignment]
    hammer(lambda: (security.hash_password(GOOD, settings=settings), security.verify_password(GOOD, "$argon2id$x", settings=settings)))
    assert probe.calls == 32
    assert probe.peak <= limit
    if limit > 1:
        assert probe.peak == limit  # the limit is a ceiling, not a serial lock


def test_the_slot_is_released_after_an_error() -> None:
    settings = Settings(_env_file=None, ENVIRONMENT="testing", PASSWORD_HASH_MAX_CONCURRENCY=1, ARGON2_MEMORY_COST=8200)  # type: ignore[arg-type]
    probe = Probe(fail_first=True)
    security.password_hasher(settings).ph = probe  # type: ignore[assignment]
    with pytest.raises(RuntimeError):
        security.hash_password(GOOD, settings=settings)
    assert security.hash_password(GOOD, settings=settings) == "$argon2id$probe"  # would hang if the slot leaked


def test_registration_and_login_paths_are_covered_by_the_limit() -> None:
    application = create_test_application(FRAMEWORK_MODULES=MODULES, PASSWORD_HASH_MAX_CONCURRENCY=2, ARGON2_MEMORY_COST=8209)
    try:
        probe = Probe(delay=0.01)
        real = security.password_hasher(application.state.settings)
        original = real.ph
        real.ph = probe  # type: ignore[assignment]
        client = HTTPTestClient(application)
        register(client, "p@example.com")  # hash through AuthService.register
        login(client, "p@example.com")  # verify (stored hash is the probe's fake -> 401, still counted)
        assert probe.calls >= 2
        assert probe.peak <= 2
        real.ph = original
    finally:
        close_test_application(application)


def test_async_event_loop_is_not_blocked_by_the_bound() -> None:
    """Endpoints are sync (thread pool): waiting for a hashing slot happens in a worker thread, not in the loop."""
    import asyncio

    settings = Settings(_env_file=None, ENVIRONMENT="testing", PASSWORD_HASH_MAX_CONCURRENCY=1, ARGON2_MEMORY_COST=8215)  # type: ignore[arg-type]
    security.password_hasher(settings).ph = Probe(delay=0.2)  # type: ignore[assignment]

    async def main() -> float:
        ticks: list[float] = []

        async def ticker() -> None:
            for _ in range(10):
                ticks.append(time.perf_counter())
                await asyncio.sleep(0.02)

        task = asyncio.create_task(ticker())
        await asyncio.gather(*(asyncio.to_thread(security.hash_password, GOOD, settings=settings) for _ in range(3)))
        await task
        return max(b - a for a, b in zip(ticks, ticks[1:]))

    assert asyncio.run(main()) < 0.15  # the loop kept ticking while three hashes queued for one slot
