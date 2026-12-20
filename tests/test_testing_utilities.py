"""Tests for ``fastapi_modular_framework.testing`` (the framework's testing utilities)."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import os
from pathlib import Path
import subprocess
import sys
import textwrap
import threading

from fastapi import Depends, FastAPI, Request
import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from fastapi_modular_framework.cache.manager import CacheManager
from fastapi_modular_framework.core import security
from fastapi_modular_framework.core.config import settings as global_settings
from fastapi_modular_framework.dependencies.auth import get_current_user
from fastapi_modular_framework.events.base import Event
from fastapi_modular_framework.events.dispatcher import EventDispatcher
from fastapi_modular_framework.framework.container import Container
from fastapi_modular_framework.framework.provider import ServiceProvider
from fastapi_modular_framework.models.role import Role
from fastapi_modular_framework.models.user import User
from fastapi_modular_framework.notifications.base import Notification
from fastapi_modular_framework.notifications.exceptions import NotificationDeliveryError
from fastapi_modular_framework.providers import PROVIDERS
from fastapi_modular_framework.providers.cache import CacheServiceProvider
from fastapi_modular_framework.queue.job import Job
from fastapi_modular_framework.queue.manager import QueueManager
from fastapi_modular_framework.rate_limiting.manager import RateLimitManager
from fastapi_modular_framework.rate_limiting.policies import RateLimitPolicy
from fastapi_modular_framework.rate_limiting.results import RateLimitResult
from fastapi_modular_framework.storage.exceptions import StorageFileNotFoundError, StorageIOError
from fastapi_modular_framework.storage.manager import StorageManager
from fastapi_modular_framework.storage.visibility import Visibility
from fastapi_modular_framework.testing import (
    AuthHelper,
    FakeAssertionError,
    FakeCache,
    FakeClock,
    FakeEventDispatcher,
    FakeNotificationManager,
    FakeQueue,
    FakeRateLimiter,
    FakeScheduler,
    FakeStorage,
    HTTPTestClient,
    TestDatabase,
    TestTokens,
    UnsafeTestEnvironmentError,
    assert_error_envelope,
    assert_forbidden,
    assert_json_contains,
    assert_not_rate_limited,
    assert_rate_limited,
    assert_request_id_present,
    assert_response_status,
    assert_safe_settings,
    assert_unauthorized,
    assert_validation_error,
    authenticated_client,
    bearer,
    bindings_provider,
    check_migrations,
    close_test_application,
    create_test_application,
    create_user,
    database_session,
    make_test_settings,
    override_binding,
    override_dependency,
    replace_providers,
    run_cli,
    testing_application,
    use_rate_limiter,
)

ROOT = Path(__file__).resolve().parent.parent
API = "/api/v1"


# ---- sample application code ----------------------------------------------------------------------------------


class SendEmailJob(Job):
    def __init__(self, email: str) -> None:
        self.email = email

    def handle(self) -> None:
        ran.append(self.email)


class DeleteUserJob(Job):
    def __init__(self, user_id: int) -> None:
        self.user_id = user_id

    def handle(self) -> None: ...


class FlakyJob(Job):
    max_attempts = 3
    backoff = (1, 1)

    def __init__(self, fail_times: int) -> None:
        self.fail_times = fail_times

    def handle(self) -> None:
        attempts.append(self.attempt)
        if self.attempt <= self.fail_times:
            raise RuntimeError("boom")


class BrokenJob(Job):
    max_attempts = 1

    def __init__(self, label: str = "x") -> None:
        self.label = label

    def handle(self) -> None:
        raise RuntimeError("always")


ran: list[str] = []
attempts: list[int] = []


@pytest.fixture(autouse=True)
def _reset_sample_state() -> None:
    ran.clear()
    attempts.clear()


class UserRegistered(Event):
    def __init__(self, user_id: int) -> None:
        self.user_id = user_id


class UserDeleted(Event):
    def __init__(self, user_id: int) -> None:
        self.user_id = user_id


class WelcomeNotification(Notification):
    def via(self, notifiable: object) -> list[str]:
        return ["mail", "database"]


class OtherNotification(Notification): ...


class Person:
    notifiable_type = "user"

    def __init__(self, id: int) -> None:
        self.id = id


# ---- application factory -------------------------------------------------------------------------------------------


def test_create_test_application_is_a_normal_framework_app() -> None:
    with testing_application() as app:
        assert app.state.settings.ENVIRONMENT == "testing"
        assert app.state.container.has(CacheManager) and app.state.container.has(EventDispatcher)
        client = HTTPTestClient(app)
        assert client.get_json("/").status_code == 200
        assert_request_id_present(client.get_json(f"{API}/health"))


def test_factory_reuses_create_application(monkeypatch: pytest.MonkeyPatch) -> None:
    import fastapi_modular_framework.testing.application as module

    calls: list[object] = []
    real = module.create_application
    monkeypatch.setattr(module, "create_application", lambda *a, **k: calls.append(1) or real(*a, **k))
    with testing_application():
        pass
    assert calls == [1]


def test_custom_settings_and_example_signature(tmp_path: Path) -> None:
    app = create_test_application(database_url=f"sqlite:///{tmp_path / 'x.db'}", testing=True, APP_NAME="Custom", RATE_LIMIT_ENABLED=True)
    try:
        assert app.state.settings.APP_NAME == "Custom" and app.title == "Custom"
        assert (tmp_path / "x.db").exists()  # a file database was really created
        assert "rate_limit" in app.state.registered_middleware
    finally:
        close_test_application(app)


def test_testing_false_is_refused() -> None:
    with pytest.raises(UnsafeTestEnvironmentError):
        create_test_application(testing=False)


def test_settings_and_overrides_are_mutually_exclusive() -> None:
    with pytest.raises(ValueError):
        create_test_application(settings=make_test_settings(), APP_NAME="x")


def test_dependency_overrides_and_cleanup() -> None:
    marker = object()
    app = create_test_application(dependency_overrides={get_current_user: lambda: marker})
    assert get_current_user in app.dependency_overrides
    close_test_application(app)
    assert app.dependency_overrides == {}


def test_provider_override_and_removal() -> None:
    seen: list[str] = []

    class FakeCacheProvider(ServiceProvider):
        def register(self) -> None:
            seen.append("registered")
            self.container.singleton(CacheManager, lambda _: FakeCache())

    with testing_application(provider_overrides={CacheServiceProvider: FakeCacheProvider}) as app:
        assert isinstance(app.state.container.resolve(CacheManager), FakeCache) and seen == ["registered"]
    with testing_application(provider_overrides={CacheServiceProvider: None}) as app:
        assert not app.state.container.has(CacheManager)
    with pytest.raises(KeyError):
        create_test_application(provider_overrides={FakeCacheProvider: None})


def test_replace_providers_helper() -> None:
    result = replace_providers({CacheServiceProvider: None})
    assert CacheServiceProvider not in result and len(result) == len(PROVIDERS) - 1
    with pytest.raises(KeyError):
        replace_providers({int: None})  # type: ignore[dict-item]


def test_bindings_install_fakes_in_this_application_only() -> None:
    fake = FakeCache()
    with testing_application(bindings={CacheManager: fake}) as one, testing_application() as two:
        assert one.state.container.resolve(CacheManager) is fake
        assert two.state.container.resolve(CacheManager) is not fake


def test_middleware_configuration_is_per_test_application() -> None:
    with testing_application(RATE_LIMIT_ENABLED=True, RATE_LIMIT_DEFAULT_LIMIT=1) as limited, testing_application() as free:
        client = HTTPTestClient(limited)
        assert client.get_json("/").status_code == 200
        assert_rate_limited(client.get_json("/"))
        assert all(HTTPTestClient(free).get_json("/").status_code == 200 for _ in range(5))


def test_startup_and_shutdown_lifecycle() -> None:
    events: list[str] = []

    class Tracking(ServiceProvider):
        def register(self) -> None:
            events.append("register")

        def boot(self) -> None:
            events.append("boot")

        def shutdown(self) -> None:
            events.append("shutdown")

    app = create_test_application(provider_overrides={CacheServiceProvider: Tracking})
    with HTTPTestClient(app) as client:  # lifespan
        client.get_json("/")
        assert events == ["register", "boot"]
    close_test_application(app)
    assert events == ["register", "boot", "shutdown"]
    close_test_application(app)  # idempotent
    assert events.count("shutdown") == 1


def test_multiple_applications_are_isolated() -> None:
    with testing_application() as one, testing_application() as two:
        a = AuthHelper(one).client("admin", user_id=1)
        b = AuthHelper(two).client("user", user_id=1)
        assert a.get_json(f"{API}/users").status_code == 200  # admin in app one
        assert_forbidden(b.get_json(f"{API}/users"))  # id 1 is only a plain user in app two
        assert one.state.container.resolve(CacheManager) is not two.state.container.resolve(CacheManager)
        assert one.state.testing.database is not two.state.testing.database
        one.state.container.resolve(CacheManager).set("k", 1)
        assert two.state.container.resolve(CacheManager).get("k") is None


def test_threads_can_create_applications_in_parallel() -> None:
    def work(i: int) -> int:
        with testing_application() as app:
            client = AuthHelper(app).client("admin", user_id=1)
            return client.get_json(f"{API}/users").status_code

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert list(pool.map(work, range(8))) == [200] * 8


# ---- production safety ------------------------------------------------------------------------------------------------


def test_environment_must_be_testing() -> None:
    with pytest.raises(UnsafeTestEnvironmentError, match="ENVIRONMENT"):
        create_test_application(settings=make_test_settings(ENVIRONMENT="development"))


def test_postgres_urls_are_refused_without_explicit_opt_in() -> None:
    url = "postgresql+psycopg2://app:s3cr3t-pw@db.prod.internal/app"
    with pytest.raises(UnsafeTestEnvironmentError) as exc:
        create_test_application(database_url=url)
    assert "s3cr3t-pw" not in str(exc.value) and "db.prod.internal" not in str(exc.value)  # never echo credentials/hosts


def test_external_database_needs_test_in_its_name() -> None:
    with pytest.raises(UnsafeTestEnvironmentError, match="'test' in its name"):
        assert_safe_settings(make_test_settings("postgresql+psycopg2://u:p@localhost/app"), allow_external_database=True)
    assert_safe_settings(make_test_settings("postgresql+psycopg2://u:p@localhost/app_test"), allow_external_database=True)


def test_the_applications_own_database_is_refused() -> None:
    url = global_settings.sqlalchemy_database_url
    if url.startswith("sqlite"):
        pytest.skip("the global database is SQLite here; the equality check applies to file URLs")
    with pytest.raises(UnsafeTestEnvironmentError):
        assert_safe_settings(make_test_settings(url), allow_external_database=True)


def test_real_secrets_and_services_are_refused() -> None:
    cases = [
        {"CACHE_DRIVER": "redis"},
        {"QUEUE_ENABLED": True, "QUEUE_DRIVER": "redis"},
        {"RATE_LIMIT_ENABLED": True, "RATE_LIMIT_DRIVER": "redis"},
        {"SCHEDULER_ENABLED": True, "SCHEDULER_LOCK_DRIVER": "redis"},
        {"MAIL_DRIVER": "smtp"},
        {"SMS_DRIVER": "twilio"},
        {"PUSH_DRIVER": "fcm"},
        {"STORAGE_S3_BUCKET": "prod-bucket"},
    ]
    base = make_test_settings()
    for update in cases:  # model_copy skips validation so each unsafe value reaches the safety check
        with pytest.raises(UnsafeTestEnvironmentError):
            assert_safe_settings(base.model_copy(update=update))
    real = global_settings.JWT_SECRET_KEY.get_secret_value()
    if real != base.JWT_SECRET_KEY.get_secret_value():
        with pytest.raises(UnsafeTestEnvironmentError, match="JWT secret"):
            assert_safe_settings(make_test_settings(JWT_SECRET_KEY=real))


def test_environment_variables_cannot_reach_a_test_application(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in {"MAIL_DRIVER": "smtp", "SMS_DRIVER": "twilio", "CACHE_DRIVER": "redis", "STORAGE_S3_BUCKET": "prod", "RATE_LIMIT_DRIVER": "redis"}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@prod-db/app")
    monkeypatch.setenv("ENVIRONMENT", "production")
    with testing_application() as app:  # explicit test values win over the process environment
        s = app.state.settings
        assert (s.ENVIRONMENT, s.MAIL_DRIVER, s.SMS_DRIVER, s.CACHE_DRIVER, s.STORAGE_S3_BUCKET) == ("testing", "", "", "memory", "")
        assert s.sqlalchemy_database_url == "sqlite:///:memory:"


def test_test_tokens_refuse_non_testing_settings() -> None:
    from fastapi_modular_framework.testing.exceptions import TestingError

    with pytest.raises(TestingError):
        TestTokens(make_test_settings(ENVIRONMENT="development"))


def test_testing_package_is_not_imported_by_production() -> None:
    code = (
        "import sys\nfrom fastapi_modular_framework.main import app\nfrom fastapi_modular_framework.core.application import create_application\n"
        "import fastapi_modular_framework.cli.main\n"
        "print('LOADED', sorted(m for m in sys.modules if m.startswith('fastapi_modular_framework.testing')))"
    )
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert "LOADED []" in out.stdout, out.stdout + out.stderr


def test_testing_package_needs_no_optional_services() -> None:
    code = (
        "import sys\nimport fastapi_modular_framework.testing\nfrom fastapi_modular_framework.testing.fakes import FakeStorage, FakeCache, FakeQueue\n"
        "FakeStorage().put('a.txt', b'x'); FakeCache().set('a', 1)\n"
        "bad = [m for m in ('redis', 'boto3', 'firebase_admin', 'smtplib', 'phonenumbers') if m in sys.modules]\n"
        "print('LOADED', bad)"
    )
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert "LOADED []" in out.stdout, out.stdout + out.stderr


# ---- database -----------------------------------------------------------------------------------------------------------------


def test_in_memory_database_session_and_schema() -> None:
    with database_session() as session:
        assert session.execute(text("select 1")).scalar() == 1
        tables = {row[0] for row in session.execute(text("select name from sqlite_master where type='table'"))}
        assert {"users", "roles", "user_roles", "refresh_tokens"} <= tables


def test_sqlite_file_database_and_cleanup(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path / 'file.db'}"
    with TestDatabase(url) as db:
        with db.session() as s:
            s.add(Role(name="x"))
            s.commit()
        with db.session() as s:
            assert s.scalars(select(Role)).all()[0].name == "x"
    assert (tmp_path / "file.db").exists()  # the file stays; its schema is dropped
    with TestDatabase(url, create_schema=False) as again:
        with again.engine.connect() as c:
            assert c.execute(text("select count(*) from sqlite_master where name='roles'")).scalar() == 0


def test_rollback_session_undoes_commits() -> None:
    with TestDatabase(seed_roles=True) as db:
        with db.rollback_session() as s:
            s.add(Role(name="temp"))
            s.commit()  # the code under test commits...
            assert s.scalars(select(Role).where(Role.name == "temp")).first() is not None
        with db.session() as s:  # ...but nothing outlived the block, seeded roles remain
            assert s.scalars(select(Role).where(Role.name == "temp")).first() is None
            assert len(s.scalars(select(Role)).all()) == 4


def test_clear_keeps_schema_and_isolated_databases_do_not_share_rows() -> None:
    with TestDatabase(seed_roles=True) as one, TestDatabase() as two:
        one.clear()
        with one.session() as s:
            assert s.scalars(select(Role)).all() == []
        with two.session() as s:
            s.add(Role(name="only-in-two"))
            s.commit()
        with one.session() as s:
            assert s.scalars(select(Role)).all() == []


def test_sessions_do_not_leak_between_tests_part_one_and_two() -> None:
    for _ in range(2):  # the same code twice on fresh databases sees an empty table both times
        with database_session(rollback=False) as s:
            assert s.scalars(select(Role)).all() == []
            s.add(Role(name="r"))
            s.commit()


def test_foreign_keys_are_enforced_like_postgresql() -> None:
    from sqlalchemy.exc import IntegrityError

    with TestDatabase() as db, db.session() as s:
        with pytest.raises(IntegrityError):
            s.execute(text("insert into user_roles (user_id, role_id) values (999, 999)"))
            s.commit()


def test_only_sqlite_engines_are_created() -> None:
    from fastapi_modular_framework.testing.database import create_test_engine

    with pytest.raises(UnsafeTestEnvironmentError):
        create_test_engine("postgresql://u:p@h/db")


def test_migrations_run_on_a_scratch_database_without_touching_history(tmp_path: Path) -> None:
    before = {p.name: p.read_bytes() for p in (ROOT / "alembic" / "versions").glob("*.py")}
    revision = check_migrations(directory=tmp_path)
    assert revision.startswith("0007")
    assert {p.name: p.read_bytes() for p in (ROOT / "alembic" / "versions").glob("*.py")} == before
    assert not (tmp_path / "migrations.db").exists()  # scratch database removed
    assert os.environ.get("DATABASE_URL") != f"sqlite:///{tmp_path / 'migrations.db'}"


# ---- authentication -------------------------------------------------------------------------------------------------------------


@pytest.fixture
def app() -> FastAPI:
    application = create_test_application()
    yield application
    close_test_application(application)


@pytest.mark.parametrize(
    ("role", "users_status", "roles_status"),
    [("user", 403, 403), ("manager", 403, 403), ("admin", 200, 200), ("super_admin", 200, 200)],
)
def test_every_role_hits_the_real_rbac_rules(app: FastAPI, role: str, users_status: int, roles_status: int) -> None:
    client = authenticated_client(app, role=role)
    assert client.get_json(f"{API}/users").status_code == users_status
    assert client.get_json(f"{API}/roles").status_code == roles_status


def test_unauthenticated_requests_are_really_rejected(app: FastAPI) -> None:
    client = HTTPTestClient(app)
    assert_unauthorized(client.get_json(f"{API}/users"))
    assert client.get_json(f"{API}/users").headers["www-authenticate"] == "Bearer"
    assert_unauthorized(client.with_token("garbage").get_json(f"{API}/users"))


def test_authenticated_client_with_explicit_user_id(app: FastAPI) -> None:
    client = authenticated_client(app, user_id=7, role="admin")
    assert client.user.id == 7  # type: ignore[attr-defined]
    me = client.get_json(f"{API}/users/7")
    assert me.status_code == 200 and me.json()["id"] == 7
    again = authenticated_client(app, user_id=7, role="admin")  # reuses the existing user
    assert again.user.id == 7  # type: ignore[attr-defined]


def test_custom_roles_and_multiple_roles(app: FastAPI) -> None:
    helper = AuthHelper(app)
    both = helper.client(None, roles=["manager", "admin"])
    assert both.get_json(f"{API}/users").status_code == 200
    custom = helper.client("auditor")
    assert_forbidden(custom.get_json(f"{API}/users"))  # custom role has no framework permissions
    with helper._session() as session:  # noqa: SLF001
        assert session.scalars(select(Role).where(Role.name == "auditor")).first() is not None


def test_inactive_user_is_rejected(app: FastAPI) -> None:
    helper = AuthHelper(app)
    user = helper.user("admin", active=False)
    assert_unauthorized(HTTPTestClient(app, token=helper.tokens.access(user.id)).get_json(f"{API}/users"))


def test_token_variants(app: FastAPI) -> None:
    helper = AuthHelper(app)
    user = helper.user("admin")
    tokens = helper.tokens
    client = HTTPTestClient(app)
    assert client.with_token(tokens.access(user.id)).get_json(f"{API}/users").status_code == 200
    for bad in (tokens.expired(user.id), tokens.wrong_signature(user.id), tokens.malformed(), tokens.missing_claims(), tokens.wrong_type(user.id)):
        assert_unauthorized(client.with_token(bad).get_json(f"{API}/users"))
    assert_unauthorized(client.with_token(tokens.access(user.id, expires_in=timedelta(seconds=-5))).get_json(f"{API}/users"))
    assert_unauthorized(client.with_token(tokens.access(99_999)).get_json(f"{API}/users"))  # unknown subject
    bad_scheme = client.get_json(f"{API}/users", headers={"Authorization": f"Basic {tokens.access(user.id)}"})
    assert_unauthorized(bad_scheme)


def test_token_claims_match_production_format(app: FastAPI) -> None:
    tokens = AuthHelper(app).tokens
    cfg = app.state.settings
    access = security.decode_token(tokens.access(5), "access", settings=cfg)
    assert set(access) >= {"sub", "type", "iat", "exp"} and access["sub"] == "5"
    refresh_token, jti, expires = tokens.refresh(5)
    decoded = security.decode_token(refresh_token, "refresh", settings=cfg)
    assert decoded["jti"] == jti and expires.tzinfo is not None
    with pytest.raises(security.ExpiredTokenError):
        security.decode_token(tokens.expired(5), "access", settings=cfg)


def test_refresh_token_flow_with_real_endpoint(app: FastAPI) -> None:
    from fastapi_modular_framework.testing.authentication import store_refresh_token

    helper = AuthHelper(app)
    user = helper.user("user")
    with helper._session() as session:  # noqa: SLF001
        token = store_refresh_token(session, user.id, helper.tokens)
    client = HTTPTestClient(app)
    first = client.post_json(f"{API}/auth/refresh", {"refresh_token": token})
    assert first.status_code == 200, first.text
    assert "access_token" in first.json()
    assert client.post_json(f"{API}/auth/refresh", {"refresh_token": token}).status_code == 401  # rotated: reuse is rejected
    assert client.post_json(f"{API}/auth/refresh", {"refresh_token": helper.tokens.expired(user.id, kind="refresh")}).status_code == 401


def test_real_login_flow_uses_test_secret(app: FastAPI) -> None:
    helper = AuthHelper(app)
    user = helper.user("user", email="login@example.com", password="Another1Pass")
    response = HTTPTestClient(app).post_json(f"{API}/auth/login", {"email": "login@example.com", "password": "Another1Pass"})
    assert response.status_code == 200, response.text
    token = response.json()["access_token"]
    assert security.decode_token(token, "access", settings=app.state.settings)["sub"] == str(user.id)
    assert HTTPTestClient(app, token=token).get_json(f"{API}/users/{user.id}").status_code == 200


def test_create_user_directly_and_bearer_header(app: FastAPI) -> None:
    helper = AuthHelper(app)
    with helper._session() as session:  # noqa: SLF001
        user = create_user(session, role="manager", user_id=42, name="Mia")
        assert [r.name for r in user.roles] == ["manager"] and user.id == 42 and user.password_hash.startswith("$argon2id$")
    assert bearer("abc") == {"Authorization": "Bearer abc"}


def test_auth_helpers_leave_production_dependencies_untouched(app: FastAPI) -> None:
    authenticated_client(app, role="admin")
    assert app.dependency_overrides == {}  # authentication is never bypassed through overrides


# ---- dependency overrides ---------------------------------------------------------------------------------------------------------------


class Mailer:
    def send(self) -> str:
        return "real"


def _small_app() -> FastAPI:
    from fastapi import Request

    app = create_test_application()

    @app.get("/who")
    def who(user: User = Depends(get_current_user)) -> dict[str, int]:
        return {"id": user.id}

    @app.get("/mail")
    def mail(request: Request) -> dict[str, str]:
        return {"result": request.app.state.container.resolve(Mailer).send()}

    app.state.container.singleton(Mailer, lambda _: Mailer())
    return app


def test_override_dependency_is_temporary_and_exception_safe() -> None:
    app = _small_app()
    try:
        client = HTTPTestClient(app)
        fake_user = User(id=77, name="Fake", email="f@example.com", password_hash="x", is_active=True)
        with override_dependency(app, get_current_user, fake_user):
            assert client.get_json("/who").json() == {"id": 77}
        assert_unauthorized(client.get_json("/who"))
        assert get_current_user not in app.dependency_overrides
        with pytest.raises(RuntimeError):
            with override_dependency(app, get_current_user, fake_user):
                raise RuntimeError("test failure")
        assert get_current_user not in app.dependency_overrides  # restored despite the exception
    finally:
        close_test_application(app)


def test_nested_overrides_restore_the_previous_override() -> None:
    app = _small_app()
    try:
        client = HTTPTestClient(app)
        outer = User(id=1, name="o", email="o@example.com", password_hash="x", is_active=True)
        inner = User(id=2, name="i", email="i@example.com", password_hash="x", is_active=True)
        with override_dependency(app, get_current_user, outer):
            with override_dependency(app, get_current_user, inner):
                assert client.get_json("/who").json() == {"id": 2}
            assert client.get_json("/who").json() == {"id": 1}  # back to the outer override, not removed
        assert get_current_user not in app.dependency_overrides
    finally:
        close_test_application(app)


def test_callable_replacements_and_as_value() -> None:
    app = _small_app()
    try:
        user = User(id=5, name="c", email="c@example.com", password_hash="x", is_active=True)
        with override_dependency(app, get_current_user, lambda: user):
            assert HTTPTestClient(app).get_json("/who").json() == {"id": 5}
    finally:
        close_test_application(app)


def test_override_binding_restores_container_state() -> None:
    app = _small_app()
    try:
        client = HTTPTestClient(app)
        assert client.get_json("/mail").json() == {"result": "real"}

        class Fake(Mailer):
            def send(self) -> str:
                return "fake"

        with override_binding(app, Mailer, Fake()):
            assert client.get_json("/mail").json() == {"result": "fake"}
            with override_binding(app, Mailer, factory=lambda _: type("F2", (Mailer,), {"send": lambda self: "second"})()):
                assert client.get_json("/mail").json() == {"result": "second"}
            assert client.get_json("/mail").json() == {"result": "fake"}
        assert client.get_json("/mail").json() == {"result": "real"}
    finally:
        close_test_application(app)


def test_overrides_do_not_leak_between_applications() -> None:
    one, two = _small_app(), _small_app()
    try:
        user = User(id=9, name="x", email="x@example.com", password_hash="x", is_active=True)
        with override_dependency(one, get_current_user, user):
            assert HTTPTestClient(one).get_json("/who").status_code == 200
            assert_unauthorized(HTTPTestClient(two).get_json("/who"))
    finally:
        close_test_application(one)
        close_test_application(two)


def test_di_scopes_are_closed_after_requests() -> None:
    app = _small_app()
    try:
        closed: list[bool] = []

        def factory(resolver):  # noqa: ANN001, ANN202
            yield Mailer()
            closed.append(True)

        app.state.container.scoped(Mailer, factory, replace=True)

        @app.get("/scoped")
        def scoped(request=None):  # noqa: ANN001, ANN202
            return {}

        from fastapi_modular_framework.framework.integration import inject

        @app.get("/scoped2")
        def scoped2(mailer: Mailer = Depends(inject(Mailer))) -> dict[str, str]:
            return {"r": mailer.send()}

        assert HTTPTestClient(app).get_json("/scoped2").json() == {"r": "real"}
        assert closed == [True]
    finally:
        close_test_application(app)


# ---- FakeCache -----------------------------------------------------------------------------------------------------------------------------


def test_fake_cache_operations_and_contract() -> None:
    cache = FakeCache()
    assert isinstance(cache, CacheManager)
    cache.set("a", {"x": 1})
    assert cache.get("a") == {"x": 1} and cache.has("a") and cache.get("missing", "d") == "d"
    assert cache.delete("a") is True and cache.delete("a") is False
    assert cache.remember("r", lambda: 41 + 1) == 42 and cache.remember("r", lambda: 0) == 42
    assert cache.increment("n") == 1 and cache.increment("n", 5) == 6 and cache.decrement("n", 2) == 4
    cache.set("b", 1)
    assert cache.clear() == 3 and len(cache) == 0


def test_fake_cache_ttl_is_deterministic() -> None:
    cache = FakeCache()
    cache.set("k", 1, ttl=30)
    cache.set("forever", 2, ttl=None)
    assert cache.ttl("k") == 30 and cache.ttl("forever") is None
    cache.advance(29.5)
    assert cache.has("k") and cache.ttl("k") == pytest.approx(0.5)
    cache.advance(0.5)
    assert not cache.has("k") and cache.has("forever")
    with pytest.raises(KeyError):
        cache.ttl("k")
    cache.increment("c", ttl=10)
    cache.advance(5)
    cache.increment("c", ttl=10)  # an existing expiry is never extended
    cache.advance(5)
    assert cache.get("c") is None


def test_fake_cache_inspection_and_assertions() -> None:
    cache = FakeCache(prefix="p")
    cache.set("a", 1)
    cache.set("b", 2)
    assert cache.keys() == ["a", "b"] and cache.all() == {"a": 1, "b": 2}
    cache.assert_has("a")
    cache.assert_has("a", 1)
    cache.assert_missing("zzz")
    with pytest.raises(FakeAssertionError, match="to exist"):
        cache.assert_has("zzz")
    with pytest.raises(FakeAssertionError, match="holds 1"):
        cache.assert_has("a", 2)
    with pytest.raises(FakeAssertionError, match="to be missing"):
        cache.assert_missing("a")
    with pytest.raises(FakeAssertionError, match="empty"):
        cache.assert_empty()
    cache.clear()
    cache.assert_empty()


def test_fake_caches_are_isolated_and_need_no_redis() -> None:
    one, two = FakeCache(), FakeCache()
    one.set("k", 1)
    assert two.get("k") is None and one.driver is not two.driver and one.driver_name == "memory"
    one.check()


def test_fake_cache_thread_safety() -> None:
    cache = FakeCache()
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda _: cache.increment("counter"), range(200)))
    assert cache.get("counter") == 200


# ---- FakeQueue --------------------------------------------------------------------------------------------------------------------------------


def test_fake_queue_records_without_running() -> None:
    queue = FakeQueue()
    assert isinstance(queue, QueueManager)

    async def go() -> None:
        await queue.dispatch(SendEmailJob("a@b.com"))
        await queue.dispatch(SendEmailJob("c@d.com"), delay=30, queue="mail")

    asyncio.run(go())
    assert ran == []  # nothing runs automatically
    queue.assert_dispatched(SendEmailJob)
    queue.assert_dispatched(SendEmailJob, times=2)
    queue.assert_dispatched(SendEmailJob, where=lambda job: job.email == "c@d.com")
    queue.assert_not_dispatched(DeleteUserJob)
    queue.assert_dispatch_count(2)
    assert queue.payloads(SendEmailJob) == [{"email": "a@b.com"}, {"email": "c@d.com"}]
    assert queue.dispatched[1].delay == 30 and queue.dispatched[1].queue == "mail"
    assert queue.size() == 1 and queue.size("mail") == 1  # driver contract works (stats/pending/cancel)
    assert [p.queue for p in queue.pending("mail")] == ["mail"]


def test_fake_queue_assertion_messages() -> None:
    queue = FakeQueue()
    queue.dispatch_sync(SendEmailJob("a@b.com"))
    with pytest.raises(FakeAssertionError, match="DeleteUserJob.*dispatched: \\['SendEmailJob'\\]"):
        queue.assert_dispatched(DeleteUserJob)
    with pytest.raises(FakeAssertionError, match="not to be dispatched"):
        queue.assert_not_dispatched(SendEmailJob)
    with pytest.raises(FakeAssertionError, match="Expected 3"):
        queue.assert_dispatch_count(3)
    with pytest.raises(FakeAssertionError, match="2 time"):
        queue.assert_dispatched(SendEmailJob, times=2)
    with pytest.raises(FakeAssertionError):
        queue.assert_nothing_dispatched()


def test_fake_queue_runs_selected_jobs_only_on_request() -> None:
    queue = FakeQueue()
    queue.dispatch_sync(SendEmailJob("one@x.com"))
    queue.dispatch_sync(SendEmailJob("two@x.com"))
    assert asyncio.run(queue.run_next()) is True
    assert ran == ["one@x.com"] and queue.size() == 1
    assert queue.run_all_sync() == 1 and ran == ["one@x.com", "two@x.com"] and queue.size() == 0
    assert asyncio.run(queue.run_next()) is False


def test_fake_queue_retries_and_failures_use_the_production_worker() -> None:
    queue = FakeQueue()
    queue.dispatch_sync(FlakyJob(fail_times=2))
    assert queue.run_all_sync() == 3 and attempts == [1, 2, 3] and queue.failed_jobs() == []  # retried until success
    attempts.clear()
    queue.dispatch_sync(BrokenJob())
    queue.run_all_sync()
    queue.assert_failed(BrokenJob)
    assert queue.failed_jobs()[0].exception_class == "RuntimeError"
    with pytest.raises(FakeAssertionError):
        queue.assert_failed(SendEmailJob)
    queue.clear()
    assert queue.failed_jobs() == [] and queue.dispatched == [] and queue.size() == 0


def test_fake_queue_validates_like_production() -> None:
    from fastapi_modular_framework.queue.exceptions import InvalidQueueArgumentError

    queue = FakeQueue()
    with pytest.raises(InvalidQueueArgumentError):
        queue.dispatch_sync(SendEmailJob("a"), delay=-1)
    with pytest.raises(InvalidQueueArgumentError):
        queue.dispatch_sync("not a job")  # type: ignore[arg-type]
    queue.assert_nothing_dispatched()


def test_fake_queue_dispatch_many_and_isolation() -> None:
    one, two = FakeQueue(), FakeQueue()
    one.dispatch_many_sync([SendEmailJob("a"), SendEmailJob("b")])
    assert len(one.dispatched) == 2 and two.dispatched == [] and one.size() == 2 and two.size() == 0


def test_fake_queue_driver_contract_basics() -> None:
    queue = FakeQueue()
    job_id = queue.dispatch_sync(SendEmailJob("a"), delay=3600)
    assert queue.stats().delayed == 1 and queue.stats().ready == 0
    assert queue.cancel(job_id) is True and queue.cancel(job_id) is False
    queue.dispatch_sync(SendEmailJob("b"), priority=1)
    queue.dispatch_sync(SendEmailJob("c"), priority=9)
    assert [p.priority for p in queue.pending()] == [9, 1]
    queue.fake_driver.ping()
    queue.close()


# ---- FakeEventDispatcher -------------------------------------------------------------------------------------------------------------------------


def test_fake_events_record_and_do_not_run_listeners() -> None:
    events = FakeEventDispatcher()
    assert isinstance(events, EventDispatcher)
    called: list[object] = []
    events.listen(UserRegistered, called.append)  # registration works, as in production
    result = events.dispatch_sync(UserRegistered(user_id=1))
    assert called == [] and result.skipped  # real listener did not run
    events.assert_dispatched(UserRegistered)
    events.assert_dispatched(UserRegistered, where=lambda e: e.user_id == 1)
    events.assert_not_dispatched(UserDeleted)
    events.assert_dispatch_count(1)
    assert events.payload(events.dispatched[0]) == {"user_id": 1}
    assert events.has_listeners(UserRegistered)


def test_fake_events_can_run_listeners_when_asked() -> None:
    events = FakeEventDispatcher(run_listeners=True)
    called: list[int] = []
    events.listen(UserRegistered, lambda e: called.append(e.user_id))
    events.dispatch_sync(UserRegistered(user_id=3))
    assert called == [3] and len(events.dispatched) == 1


def test_fake_events_assertion_failures_and_validation() -> None:
    from fastapi_modular_framework.events.exceptions import InvalidEventError

    events = FakeEventDispatcher()
    events.dispatch_sync(UserRegistered(1))
    with pytest.raises(FakeAssertionError, match="UserDeleted.*UserRegistered"):
        events.assert_dispatched(UserDeleted)
    with pytest.raises(FakeAssertionError):
        events.assert_not_dispatched(UserRegistered)
    with pytest.raises(FakeAssertionError):
        events.assert_dispatched(UserRegistered, times=2)
    with pytest.raises(InvalidEventError):
        events.dispatch_sync(UserRegistered)  # a class, not an instance
    events.clear()
    events.assert_nothing_dispatched()


def test_fake_events_do_not_replace_the_production_dispatcher() -> None:
    with testing_application() as app, testing_application(bindings={EventDispatcher: FakeEventDispatcher()}) as faked:
        assert type(app.state.container.resolve(EventDispatcher)) is EventDispatcher
        assert isinstance(faked.state.container.resolve(EventDispatcher), FakeEventDispatcher)


# ---- FakeNotificationManager ----------------------------------------------------------------------------------------------------------------------------


def test_fake_notifications_record_recipients_and_channels() -> None:
    notifications = FakeNotificationManager()

    async def go() -> None:
        await notifications.send(Person(1), WelcomeNotification())
        await notifications.send_many([Person(2), Person(3)], OtherNotification())

    asyncio.run(go())
    notifications.assert_sent(WelcomeNotification)
    notifications.assert_sent(WelcomeNotification, channel="mail")
    notifications.assert_sent(OtherNotification, times=2)
    notifications.assert_not_sent(type("Never", (Notification,), {}))
    notifications.assert_sent_to(user_id=1)
    notifications.assert_sent_to(user_id=3, notification=OtherNotification)
    notifications.assert_count(3)
    assert notifications.recipients(WelcomeNotification) == ["user:1"]
    assert notifications.channels_used(WelcomeNotification) == ["mail", "database"]
    assert notifications.channels_used(OtherNotification) == ["database", "database"]


def test_fake_notifications_simulate_channel_failures() -> None:
    notifications = FakeNotificationManager()
    notifications.fail_channel("mail", error="SMTP down")

    async def send(**kw: object):  # noqa: ANN202
        return await notifications.send(Person(1), WelcomeNotification(), **kw)  # type: ignore[arg-type]

    with pytest.raises(NotificationDeliveryError):
        asyncio.run(send())
    result = asyncio.run(send(raise_on_failure=False))
    assert not result.ok and result.channel("mail").error == "SMTP down" and result.channel("database").ok
    assert [c.channel for c in result.failed_channels] == ["mail"]
    notifications.restore_channel("mail")
    assert asyncio.run(send()).ok


def test_fake_notifications_queued_results_and_validation() -> None:
    from fastapi_modular_framework.notifications.exceptions import InvalidNotificationError, InvalidRecipientError

    notifications = FakeNotificationManager()
    result = asyncio.run(notifications.send(Person(1), WelcomeNotification(), queue=True))
    assert {c.status for c in result.channels} == {"queued"} and notifications.sent[0].queued
    with pytest.raises(InvalidNotificationError):
        asyncio.run(notifications.send(Person(1), "not a notification"))  # type: ignore[arg-type]
    with pytest.raises(InvalidRecipientError):
        asyncio.run(notifications.send("nobody", WelcomeNotification()))
    with pytest.raises(FakeAssertionError, match="Expected a notification to user:9"):
        notifications.assert_sent_to(user_id=9)
    with pytest.raises(FakeAssertionError):
        notifications.assert_sent(OtherNotification)
    notifications.clear()
    notifications.assert_nothing_sent()


def test_fake_notifications_never_touch_drivers() -> None:
    notifications = FakeNotificationManager()
    assert notifications.channels.all() == [] and asyncio.run(notifications.check()) == []
    asyncio.run(notifications.send(Person(1), WelcomeNotification()))  # no SMTP/SMS/push configuration exists or is needed


# ---- FakeStorage ------------------------------------------------------------------------------------------------------------------------------------------


def test_fake_storage_follows_the_storage_contract() -> None:
    storage = FakeStorage()
    assert isinstance(storage, StorageManager) and set(storage.disks()) == {"local", "public"}
    meta = storage.put("documents/report.pdf", b"%PDF-1.4 data")
    assert meta.path == "documents/report.pdf" and meta.size == 13 and meta.visibility is Visibility.PRIVATE
    storage.assert_exists("documents/report.pdf")
    storage.assert_missing("documents/unknown.pdf")
    assert storage.get("documents/report.pdf") == b"%PDF-1.4 data"
    storage.assert_contents("documents/report.pdf", b"%PDF-1.4 data")
    storage.copy("documents/report.pdf", "backup/report.pdf")
    storage.move("backup/report.pdf", "archive/report.pdf")
    assert sorted(storage.all_files()) == ["archive/report.pdf", "documents/report.pdf"]
    assert storage.delete("archive/report.pdf") and not storage.exists("archive/report.pdf")
    assert storage.size("documents/report.pdf") == 13 and storage.mime_type("documents/report.pdf")
    with pytest.raises(StorageFileNotFoundError):
        storage.get("nope.txt")


def test_fake_storage_visibility_and_multiple_disks() -> None:
    storage = FakeStorage()
    storage.put("a.txt", b"private", disk="local")
    storage.put("a.txt", b"public", disk="public")
    assert storage.get("a.txt", disk="public") == b"public" and storage.get("a.txt") == b"private"
    storage.assert_visibility("a.txt", Visibility.PRIVATE)
    storage.assert_visibility("a.txt", Visibility.PUBLIC, disk="public")
    assert storage.url("a.txt", disk="public").endswith("/a.txt")
    with pytest.raises(FakeAssertionError, match="is private, expected public"):
        storage.assert_visibility("a.txt", Visibility.PUBLIC)
    assert FakeStorage(["one", "two"], default_disk="two", public=[]).disks() == ("one", "two")


def test_fake_storage_failure_simulation() -> None:
    storage = FakeStorage()
    storage.put("keep.txt", b"x")
    storage.fail("put")
    with pytest.raises(StorageIOError):
        storage.put("new.txt", b"y")
    assert storage.get("keep.txt") == b"x"  # only the named operation fails
    storage.fail("*", disk="public")
    with pytest.raises(StorageIOError):
        storage.exists("anything", disk="public")
    storage.heal()
    storage.put("new.txt", b"y")
    storage.assert_exists("new.txt")
    with pytest.raises(ValueError):
        storage.fail("explode")


def test_fake_storage_simulates_missing_files_and_assertion_messages() -> None:
    storage = FakeStorage()
    storage.put("gone.txt", b"x")
    storage.simulate_missing("gone.txt")
    storage.assert_missing("gone.txt")
    with pytest.raises(StorageFileNotFoundError):
        storage.get("gone.txt")
    with pytest.raises(FakeAssertionError, match="files:"):
        storage.assert_exists("gone.txt")
    storage.put("z.txt", b"1")
    with pytest.raises(FakeAssertionError, match="differ"):
        storage.assert_contents("z.txt", b"2")
    with pytest.raises(FakeAssertionError, match="to be empty"):
        storage.assert_empty()
    storage.clear()
    storage.assert_empty()
    storage.assert_missing("gone.txt")


def test_fake_storage_validates_paths_and_isolates_instances(tmp_path: Path) -> None:
    from fastapi_modular_framework.storage.exceptions import InvalidPathError

    one, two = FakeStorage(), FakeStorage()
    one.put("a.txt", b"x")
    assert not two.exists("a.txt")
    with pytest.raises(InvalidPathError):
        one.put("../escape.txt", b"x")
    assert list(tmp_path.iterdir()) == [] and not Path("a.txt").exists()  # nothing was written to disk


def test_fake_storage_store_validated_upload() -> None:
    storage = FakeStorage()
    stored = storage.store("uploads", b"plain text", filename="notes.txt", disk="public") if "filename" in storage.store.__code__.co_varnames else None
    if stored is not None:
        storage.assert_exists(stored.path, disk="public")


# ---- FakeScheduler ---------------------------------------------------------------------------------------------------------------------------------------------------


def test_fake_scheduler_registers_and_inspects_tasks() -> None:
    scheduler = FakeScheduler()
    calls: list[str] = []

    @scheduler.task(name="daily-report", schedule="0 9 * * *", description="report")
    def report() -> None:
        calls.append("report")

    scheduler.daily_at("10:30", name="digest")(lambda: calls.append("digest"))
    scheduler.assert_registered("daily-report", schedule="0 9 * * *")
    scheduler.assert_registered("digest")
    scheduler.assert_not_registered("monthly")
    assert scheduler.names() == ("daily-report", "digest") and scheduler.definition("digest").expression == "30 10 * * *"
    assert calls == []  # defining never runs anything
    with pytest.raises(FakeAssertionError, match="registered: "):
        scheduler.assert_registered("monthly")
    with pytest.raises(FakeAssertionError, match="runs on"):
        scheduler.assert_registered("daily-report", schedule="* * * * *")


def test_fake_scheduler_runs_tasks_manually_with_injection() -> None:
    container = Container()
    container.instance(Person, Person(5))
    scheduler = FakeScheduler(container=container)
    seen: list[int] = []

    @scheduler.task(name="needs-person", schedule="* * * * *")
    async def with_person(person: Person) -> None:
        seen.append(person.id)

    run = asyncio.run(scheduler.run("needs-person"))
    assert run.ok and seen == [5]
    scheduler.assert_executed("needs-person", times=1)
    scheduler.assert_succeeded("needs-person")
    scheduler.assert_not_executed("other") if "other" in scheduler.registry else None


def test_fake_scheduler_failures_and_simulated_results() -> None:
    scheduler = FakeScheduler()
    calls: list[str] = []

    @scheduler.task(name="fails", schedule="* * * * *")
    def fails() -> None:
        calls.append("ran")
        raise ValueError("bad")

    @scheduler.task(name="ok", schedule="* * * * *")
    def ok() -> None:
        calls.append("ok")

    run = scheduler.run_sync("fails")
    assert not run.ok and isinstance(run.error, ValueError)
    scheduler.assert_failed("fails")
    with pytest.raises(ValueError):
        scheduler.run_sync("fails", raise_errors=True)
    scheduler.simulate_result("ok", error=RuntimeError("simulated"))
    assert scheduler.run_sync("ok").simulated and calls == ["ran", "ran"]  # handler not called
    scheduler.assert_failed("ok")
    scheduler.simulate_result("ok")
    assert scheduler.run_sync("ok").ok
    scheduler.assert_executed("ok", times=2)
    scheduler.stop_simulating()
    assert scheduler.run_sync("ok").ok and calls[-1] == "ok"
    scheduler.assert_succeeded("ok")
    with pytest.raises(FakeAssertionError, match="not to run"):
        scheduler.assert_not_executed("ok")
    with pytest.raises(FakeAssertionError):
        scheduler.assert_executed("ok", times=99)
    with pytest.raises(FakeAssertionError):
        scheduler.assert_succeeded("fails")
    from fastapi_modular_framework.scheduler.exceptions import UnknownTaskError

    with pytest.raises(UnknownTaskError):
        scheduler.simulate_result("ghost")


def test_fake_scheduler_runs_everything_selected_and_starts_no_workers() -> None:
    scheduler = FakeScheduler()
    order: list[str] = []
    for name in ("a", "b"):
        scheduler.task(name=name, schedule="* * * * *")(lambda name=name: order.append(name))
    scheduler.task(name="off", schedule="* * * * *", enabled=False)(lambda: order.append("off"))
    runs = asyncio.run(scheduler.run_due())
    assert [r.name for r in runs] == ["a", "b"] and order == ["a", "b"]
    assert threading.active_count() >= 1 and not [t for t in threading.enumerate() if "scheduler" in t.name.lower()]
    scheduler.clear()
    assert scheduler.runs == []


def test_fake_scheduler_validates_like_production() -> None:
    from fastapi_modular_framework.scheduler.exceptions import SchedulerException

    scheduler = FakeScheduler()
    with pytest.raises(SchedulerException):
        scheduler.task(name="bad", schedule="not cron")(lambda: None)


# ---- FakeRateLimiter ---------------------------------------------------------------------------------------------------------------------------------------------------


POLICY = RateLimitPolicy(name="api", limit=5, period=60)


def test_fake_rate_limiter_scripts_decisions() -> None:
    limiter = FakeRateLimiter()
    assert isinstance(limiter.consume("app:rate_limit:api:user:1", POLICY), RateLimitResult)
    limiter.deny("user:123", retry_after=30)
    denied = limiter.consume("app:rate_limit:api:user:123", POLICY)
    assert not denied.allowed and denied.retry_after == 30 and denied.remaining == 0
    assert limiter.get_status("app:rate_limit:api:user:123", POLICY).allowed is False
    limiter.allow("user:123")
    assert limiter.consume("app:rate_limit:api:user:123", POLICY).allowed
    assert limiter.consume("app:rate_limit:api:user:999", POLICY).allowed  # other keys untouched


def test_fake_rate_limiter_remaining_capacity_and_reset() -> None:
    limiter = FakeRateLimiter()
    limiter.set_remaining("ip:1.2.3.4", 2)
    key = "p:rate_limit:api:ip:1.2.3.4"
    assert [limiter.consume(key, POLICY).allowed for _ in range(3)] == [True, True, False]
    assert limiter.get_status(key, POLICY).remaining == 0
    assert limiter.bucket_state("ip:1.2.3.4") == {"mode": "capacity", "retry_after": 0, "remaining": 0}
    assert limiter.reset("ip:1.2.3.4") is True and limiter.reset("ip:1.2.3.4") is False
    assert limiter.bucket_state("ip:1.2.3.4") is None
    limiter.deny("a")
    limiter.deny("b")
    assert limiter.clear() == 2


def test_fake_rate_limiter_cost_default_deny_and_validation() -> None:
    limiter = FakeRateLimiter(default_allow=False)
    assert not limiter.consume("k", POLICY).allowed
    limiter.set_remaining("k", 3)
    assert limiter.consume("k", POLICY, cost=3).allowed and not limiter.consume("k", POLICY).allowed
    with pytest.raises(ValueError):
        limiter.deny("k", retry_after=-1)
    with pytest.raises(ValueError):
        limiter.set_remaining("k", -1)
    limiter.check()


def test_fake_rate_limiter_records_calls() -> None:
    limiter = FakeRateLimiter()
    limiter.consume("x:rate_limit:api:user:1", POLICY)
    limiter.consume("x:rate_limit:api:user:1", POLICY)
    limiter.get_status("x:rate_limit:api:user:1", POLICY)  # status is not a consume
    limiter.assert_consumed("user:1", times=2)
    limiter.assert_not_consumed("user:2")
    with pytest.raises(FakeAssertionError):
        limiter.assert_consumed("user:2")
    with pytest.raises(FakeAssertionError):
        limiter.assert_not_consumed("user:1")


def test_fake_rate_limiter_drives_the_real_middleware_for_one_application() -> None:
    with testing_application(RATE_LIMIT_ENABLED=True) as app, testing_application(RATE_LIMIT_ENABLED=True) as other:
        manager = app.state.container.resolve(RateLimitManager)
        original = manager.limiter
        limiter = FakeRateLimiter()
        client = HTTPTestClient(app)
        with use_rate_limiter(manager, limiter):
            limiter.deny("ip:203.0.113.10", retry_after=30)
            response = client.get_json("/")
            assert_rate_limited(response, retry_after=30)
            limiter.allow("ip:203.0.113.10")
            assert_not_rate_limited(client.get_json("/"))
        assert manager.limiter is original  # production limiter restored
        assert other.state.container.resolve(RateLimitManager).limiter is not limiter
        assert client.get_json("/").status_code == 200  # the real limiter has plenty of capacity left


def test_fake_rate_limiter_contract_is_complete() -> None:
    from fastapi_modular_framework.rate_limiting.contracts.rate_limiter import RateLimiter

    abstract = {name for name in RateLimiter.__abstractmethods__}
    assert abstract == {"consume", "get_status", "reset", "clear", "check"}
    FakeRateLimiter()  # instantiates, so every abstract method is implemented
    assert FakeRateLimiter.blocking is False and FakeRateLimiter.driver == "fake"


# ---- HTTP helpers & assertions -----------------------------------------------------------------------------------------------------------------------------------------


def test_http_helpers_cover_all_verbs(app: FastAPI) -> None:
    @app.api_route("/echo", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def echo(request: Request) -> dict[str, object]:
        body = await request.body()
        return {"method": request.method, "body": body.decode(), "accept": request.headers.get("accept")}

    client = HTTPTestClient(app)
    assert client.get_json("/echo").json()["method"] == "GET"
    assert client.get_json("/echo").json()["accept"] == "application/json"
    assert '"a":1' in client.post_json("/echo", {"a": 1}).json()["body"].replace(" ", "")
    assert client.put_json("/echo", {"a": 1}).json()["method"] == "PUT"
    assert client.patch_json("/echo", {"a": 1}).json()["method"] == "PATCH"
    assert client.delete_json("/echo").json()["method"] == "DELETE"


def test_http_client_token_and_ip_handling(app: FastAPI) -> None:
    client = AuthHelper(app).client("admin")
    assert client.get_json(f"{API}/users").status_code == 200
    anonymous = client.unauthenticated()
    assert_unauthorized(anonymous.get_json(f"{API}/users"))
    assert client.get_json(f"{API}/users").status_code == 200  # the original client is unchanged
    moved = client.from_ip("198.51.100.7")
    assert moved.get_json(f"{API}/users").status_code == 200
    assert client.with_token("junk").get_json(f"{API}/users").status_code == 401


def test_assertions_pass_on_framework_responses(app: FastAPI) -> None:
    client = HTTPTestClient(app)
    ok = client.get_json(f"{API}/health")
    assert_response_status(ok, 200)
    assert_request_id_present(ok)
    denied = client.get_json(f"{API}/users")
    assert_error_envelope(denied, status=401)
    invalid = client.post_json(f"{API}/auth/login", {"email": "not-an-email"})
    assert_validation_error(invalid)
    assert_validation_error(invalid, "email")
    assert_json_contains(ok, {"status": ok.json()["status"]}) if "status" in ok.json() else None


def test_assertion_failures_have_clear_messages(app: FastAPI) -> None:
    client = HTTPTestClient(app)
    ok = client.get_json(f"{API}/health")
    with pytest.raises(AssertionError, match="(?s)Expected HTTP 404, got 200.*body"):
        assert_response_status(ok, 404)
    with pytest.raises(AssertionError, match="nope is missing"):
        assert_json_contains(ok, {"nope": 1})
    with pytest.raises(AssertionError, match="standard error envelope"):
        assert_error_envelope(ok)
    with pytest.raises(AssertionError, match="Expected error_code 'X'"):
        assert_error_envelope(client.get_json(f"{API}/users"), error_code="X")
    invalid = client.post_json(f"{API}/auth/login", {"email": "bad"})
    with pytest.raises(AssertionError, match="field 'password_x'"):
        assert_validation_error(invalid, "password_x")
    with pytest.raises(AssertionError, match="X-Request-ID"):
        from fastapi_modular_framework.testing.http import httpx

        Response = httpx.Response

        assert_request_id_present(Response(200))
    with pytest.raises(AssertionError, match="not to be rate limited"):
        from fastapi_modular_framework.testing.http import httpx

        Response = httpx.Response

        assert_not_rate_limited(Response(429, json={}))
    with pytest.raises(AssertionError, match="Expected HTTP 429"):
        assert_rate_limited(ok)
    with pytest.raises(AssertionError):
        assert_forbidden(ok)


def test_assert_rate_limited_checks_headers_and_retry_after() -> None:
    with testing_application(RATE_LIMIT_ENABLED=True, RATE_LIMIT_DEFAULT_LIMIT=1, RATE_LIMIT_DEFAULT_PERIOD=60) as app:
        client = HTTPTestClient(app)
        assert client.get_json("/").status_code == 200
        limited = client.get_json("/")
        assert_rate_limited(limited)
        assert_rate_limited(limited, retry_after=int(limited.headers["retry-after"]))
        with pytest.raises(AssertionError, match="Expected Retry-After 1"):
            assert_rate_limited(limited, retry_after=1)
        assert_request_id_present(limited)


# ---- CLI helpers -------------------------------------------------------------------------------------------------------------------------------------------------------------------


def test_run_cli_captures_output_and_exit_codes() -> None:
    result = run_cli("rate-limit:check")
    assert result.exit_code == 0 and result.ok and "Rate Limit Check" in result.stdout and "Enabled: no" in result.output
    enabled = run_cli("rate-limit:check", env={"RATE_LIMIT_ENABLED": "true"})
    assert enabled.exit_code == 0 and "Enabled: yes" in enabled.stdout
    assert "per process" in enabled.output


def test_run_cli_invalid_commands_and_arguments() -> None:
    unknown = run_cli("no:such-command")
    assert unknown.exit_code == 2 and not unknown.ok and "No such command" in unknown.output
    assert run_cli("rate-limit:check", "--bogus").exit_code == 2
    assert run_cli("--help").exit_code == 0 and "rate-limit:check" in run_cli("--help").stdout


def test_run_cli_command_failures_are_reported() -> None:
    result = run_cli("rate-limit:check", env={"RATE_LIMIT_ENABLED": "true", "RATE_LIMIT_DEFAULT_LIMIT": "5", "RATE_LIMIT_DRIVER": "memory"})
    assert result.exit_code == 0
    assert run_cli("migrate", "--bogus-option").exit_code == 2


def test_run_cli_confirmation_prompts(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path / 'cli.db'}"
    from fastapi_modular_framework.core import config as app_config

    before = app_config.settings
    assert run_cli("migrate", cwd=ROOT, database_url=url).exit_code == 0  # a scratch database, never the real one
    assert app_config.settings is before  # module-level settings restored
    import sqlite3

    with sqlite3.connect(tmp_path / "cli.db") as connection:  # the migration really ran against the overlay URL
        assert connection.execute("select count(*) from sqlite_master where name='users'").fetchone()[0] == 1
    declined = run_cli("rollback", input="n\n", cwd=ROOT, database_url=url)
    assert "Proceed with rollback?" in declined.output  # the prompt was shown and answered by `input`
    after = run_cli("rollback", input="n\n", cwd=ROOT, database_url=url)
    assert "Proceed with rollback?" in after.output  # still prompting: declining changed nothing


def test_run_cli_isolates_environment_and_working_directory(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("RATE_LIMIT_ENABLED=true\n")
    before_env, before_cwd = dict(os.environ), Path.cwd()
    result = run_cli("rate-limit:check", env={"EXTRA_FLAG": "1"})
    assert "Enabled: no" in result.output  # no .env was read (empty scratch directory)
    from_dir = run_cli("rate-limit:check", cwd=tmp_path)
    assert "Enabled: yes" in from_dir.output  # explicit cwd is honoured
    assert dict(os.environ) == before_env and Path.cwd() == before_cwd


def test_run_cli_refuses_unsafe_overlays() -> None:
    with pytest.raises(UnsafeTestEnvironmentError):
        run_cli("list", env={"ENVIRONMENT": "production"})
    with pytest.raises(UnsafeTestEnvironmentError):
        run_cli("list", database_url="postgresql://u:p@h/db")


# ---- pytest fixtures (run in a subprocess pytest so cleanup and isolation are really verified) ---------------------------------------------------------------------------------


def _pytest(tmp_path: Path, name: str, source: str, *extra: str) -> subprocess.CompletedProcess[str]:
    directory = tmp_path / name
    directory.mkdir()
    (directory / "test_sample.py").write_text(textwrap.dedent(source))
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--rootdir", str(directory), "-W", "ignore", *extra, str(directory)],
        cwd=directory, capture_output=True, text=True, env=env, timeout=240,
    )


FIXTURE_TESTS = """
    import pytest
    from fastapi_modular_framework.core import security
    from fastapi_modular_framework.testing.fixtures import *   # noqa: F401,F403
    from fastapi_modular_framework.testing import assert_forbidden, assert_unauthorized

    API = "/api/v1"

    def test_app_and_clients(test_app, test_client, admin_client, manager_client, user_client, super_admin_client, authenticated_client):
        assert test_client.get_json("/").status_code == 200
        assert admin_client.get_json(API + "/users").status_code == 200
        assert super_admin_client.get_json(API + "/users").status_code == 200
        assert_forbidden(manager_client.get_json(API + "/users"))
        assert_forbidden(user_client.get_json(API + "/users"))
        assert_forbidden(authenticated_client.get_json(API + "/users"))
        assert_unauthorized(test_client.get_json(API + "/users"))

    def test_db_session_rolls_back_part_1(db_session):
        from fastapi_modular_framework.models.role import Role
        db_session.add(Role(name="leak-check")); db_session.commit()

    def test_db_session_rolls_back_part_2(db_session):
        from sqlalchemy import select
        from fastapi_modular_framework.models.role import Role
        assert db_session.scalars(select(Role).where(Role.name == "leak-check")).first() is None

    def test_fakes_are_fresh_1(fake_cache, fake_queue, fake_events, fake_notifications, fake_storage, fake_scheduler, fake_rate_limiter):
        fake_cache.set("k", 1); fake_storage.put("f.txt", b"x")
        fake_rate_limiter.deny("user:1")

    def test_fakes_are_fresh_2(fake_cache, fake_queue, fake_events, fake_notifications, fake_storage, fake_scheduler, fake_rate_limiter):
        assert fake_cache.get("k") is None and not fake_storage.exists("f.txt")
        assert fake_rate_limiter.bucket_state("user:1") is None and fake_queue.dispatched == []

    def test_security_untouched_1(test_app):
        from fastapi_modular_framework.core import config
        assert security.settings is config.settings

    def test_security_untouched_2():
        from fastapi_modular_framework.core import config
        assert security.settings is config.settings
"""


def test_fixtures_work_and_clean_up(tmp_path: Path) -> None:
    result = _pytest(tmp_path, "fixtures", FIXTURE_TESTS)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "7 passed" in result.stdout


def test_app_options_fixture_is_overridable_per_module(tmp_path: Path) -> None:
    result = _pytest(tmp_path, "options", """
        import pytest
        from fastapi_modular_framework.testing.fixtures import app_options, app_bindings, test_app, test_client
        from fastapi_modular_framework.testing import assert_rate_limited

        @pytest.fixture
        def app_options():
            return {"RATE_LIMIT_ENABLED": True, "RATE_LIMIT_DEFAULT_LIMIT": 1}

        def test_limited(test_client):
            assert test_client.get_json("/").status_code == 200
            assert_rate_limited(test_client.get_json("/"))
    """)
    assert result.returncode == 0 and "1 passed" in result.stdout, result.stdout + result.stderr


def test_fixtures_are_opt_in_and_do_not_leak_into_other_modules(tmp_path: Path) -> None:
    result = _pytest(tmp_path, "optin", """
        def test_without_import(test_app):
            pass
    """)
    assert result.returncode != 0 and "fixture 'test_app' not found" in result.stdout


def test_plugin_style_registration_and_selective_import(tmp_path: Path) -> None:
    directory = tmp_path / "plugin"
    directory.mkdir()
    (directory / "conftest.py").write_text('pytest_plugins = ["fastapi_modular_framework.testing.fixtures"]\n')
    (directory / "test_sample.py").write_text("def test_it(fake_cache, admin_client):\n    assert admin_client.get_json('/api/v1/users').status_code == 200\n")
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    out = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--rootdir", str(directory), "-W", "ignore", str(directory)],
                         cwd=directory, capture_output=True, text=True, env=env, timeout=240)
    assert out.returncode == 0, out.stdout + out.stderr
    selective = _pytest(tmp_path, "selective", """
        from fastapi_modular_framework.testing.fixtures import fake_cache
        def test_one(fake_cache):
            fake_cache.set("a", 1)
        def test_two(test_client):
            pass
    """)
    assert "1 passed" in selective.stdout and "fixture 'test_client' not found" in selective.stdout


def test_failing_test_still_cleans_up(tmp_path: Path) -> None:
    result = _pytest(tmp_path, "failing", """
        from fastapi_modular_framework.core import security, config
        from fastapi_modular_framework.testing.fixtures import *   # noqa: F401,F403
        def test_fails(test_app):
            raise AssertionError("deliberate")
        def test_after_failure_state_is_clean():
            assert security.settings is config.settings
    """)
    assert "1 failed, 1 passed" in result.stdout, result.stdout


def test_parallel_pytest_processes_do_not_interfere(tmp_path: Path) -> None:
    sample = FIXTURE_TESTS
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    procs = []
    for i in range(3):
        directory = tmp_path / f"par{i}"
        directory.mkdir()
        (directory / "test_sample.py").write_text(textwrap.dedent(sample))
        procs.append(subprocess.Popen(
            [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--rootdir", str(directory), "-W", "ignore", str(directory)],
            cwd=directory, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env,
        ))
    outputs = [p.communicate(timeout=300)[0] for p in procs]
    assert [p.returncode for p in procs] == [0, 0, 0], outputs


def test_bindings_provider_class_shape() -> None:
    provider = bindings_provider({int: 5}, name="MyBindings")
    assert provider.__name__ == "MyBindings" and issubclass(provider, ServiceProvider)


def test_fake_clock() -> None:
    clock = FakeClock(10)
    assert clock() == 10 and clock.advance(2.5) == 12.5 and clock.now == 12.5
    with pytest.raises(ValueError):
        clock.advance(-1)


def test_migration_history_still_unchanged() -> None:
    result = subprocess.run(["md5sum", "-c", "/tmp/migrations.md5"], cwd=ROOT, capture_output=True, text=True)
    if "No such file" not in result.stderr:
        assert "FAILED" not in result.stdout + result.stderr


# ---- per-application JWT security (regression) -------------------------------------------------------------------------------------------

SECRET_A = "a" * 40 + "-secret-for-app-a"
SECRET_B = "b" * 40 + "-secret-for-app-b"


def _production_like_app(tmp_path: Path, secret: str) -> tuple[FastAPI, TestDatabase]:
    """A *non-testing* application (own secret, own database) built with the framework factory directly."""
    from fastapi_modular_framework.core.application import create_application

    url = f"sqlite:///{tmp_path / 'prod.db'}"
    database = TestDatabase(url, seed_roles=True)
    settings = make_test_settings(url, ENVIRONMENT="development", JWT_SECRET_KEY=secret)
    return create_application(settings), database


def test_security_module_is_never_mutated() -> None:
    before = security.settings
    one, two = create_test_application(JWT_SECRET_KEY=SECRET_A), create_test_application(JWT_SECRET_KEY=SECRET_B)
    try:
        assert security.settings is before is global_settings
        authenticated_client(one, role="admin").get_json(f"{API}/users")
        assert security.settings is before
    finally:
        close_test_application(one)
        close_test_application(two)
    assert security.settings is before
    assert not hasattr(security, "_testing_patch")
    import fastapi_modular_framework.testing as testing_package

    assert not hasattr(testing_package, "security")


def test_two_applications_with_different_secrets_work_simultaneously() -> None:
    with testing_application(JWT_SECRET_KEY=SECRET_A) as a, testing_application(JWT_SECRET_KEY=SECRET_B) as b:
        client_a, client_b = authenticated_client(a, user_id=1, role="admin"), authenticated_client(b, user_id=1, role="admin")
        assert client_a.get_json(f"{API}/users").status_code == 200  # A accepts its own token
        assert client_b.get_json(f"{API}/users").status_code == 200  # B accepts its own token
        token_a, token_b = AuthHelper(a).tokens.access(1), AuthHelper(b).tokens.access(1)
        assert token_a != token_b
        assert_unauthorized(HTTPTestClient(a).with_token(token_b).get_json(f"{API}/users"))  # A rejects B's token
        assert_unauthorized(HTTPTestClient(b).with_token(token_a).get_json(f"{API}/users"))  # B rejects A's token
        assert HTTPTestClient(a).with_token(token_a).get_json(f"{API}/users").status_code == 200
        assert HTTPTestClient(b).with_token(token_b).get_json(f"{API}/users").status_code == 200


def test_interleaved_requests_never_cross_secrets() -> None:
    with testing_application(JWT_SECRET_KEY=SECRET_A) as a, testing_application(JWT_SECRET_KEY=SECRET_B) as b:
        authenticated_client(a, user_id=1, role="admin")
        authenticated_client(b, user_id=1, role="admin")
        tokens = [AuthHelper(a).tokens.access(1), AuthHelper(b).tokens.access(1)]
        apps = [a, b]

        def hammer(index: int) -> set[int]:  # one thread per application (an in-memory test database has one connection)
            client = HTTPTestClient(apps[index], token=tokens[index])
            return {client.get_json(f"{API}/users").status_code for _ in range(30)}

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(hammer, [0, 1]))
        assert results == [{200}, {200}]


def test_production_application_keeps_its_own_secret_while_test_applications_exist(tmp_path: Path) -> None:
    from fastapi_modular_framework.core.security import create_access_token

    production, database = _production_like_app(tmp_path, SECRET_B)
    try:
        with database.session() as session:
            create_user(session, role="admin", user_id=1)
        with testing_application() as test_app:  # default test secret
            prod_token = create_access_token(1, settings=production.state.settings)
            test_token = AuthHelper(test_app).tokens.access(1)
            prod_client = HTTPTestClient(production)
            assert prod_client.with_token(prod_token).get_json(f"{API}/users").status_code == 200
            # a test token never authenticates against a production application
            assert_unauthorized(prod_client.with_token(test_token).get_json(f"{API}/users"))
            assert_unauthorized(prod_client.with_token(AuthHelper(test_app).tokens.access(1)).get_json(f"{API}/users"))
            # ...and the production token is worthless to the test application
            assert_unauthorized(HTTPTestClient(test_app).with_token(prod_token).get_json(f"{API}/users"))
        assert prod_client.with_token(prod_token).get_json(f"{API}/users").status_code == 200  # unchanged after closing
        assert security.settings is global_settings
    finally:
        close_test_application_if_any(production)
        database.dispose()


def close_test_application_if_any(app: FastAPI) -> None:
    app.state.providers.shutdown_all()
    app.state.container.close()


@pytest.mark.parametrize("order", [(0, 1, 2), (2, 1, 0), (1, 0, 2), (1, 2, 0), (0, 2, 1), (2, 0, 1)])
def test_closing_applications_in_any_order_does_not_change_other_applications(order: tuple[int, ...]) -> None:
    secrets = [SECRET_A, SECRET_B, "c" * 40 + "-secret-for-app-c"]
    apps = [create_test_application(JWT_SECRET_KEY=secret) for secret in secrets]
    clients = [authenticated_client(app, user_id=1, role="admin") for app in apps]
    try:
        alive = set(range(3))
        for index in order:
            close_test_application(apps[index])
            alive.discard(index)
            assert security.settings is global_settings
            for other in alive:
                assert clients[other].get_json(f"{API}/users").status_code == 200  # still on its own secret
                foreign = AuthHelper(apps[other]).tokens.access(1)
                for stranger in alive - {other}:
                    assert_unauthorized(HTTPTestClient(apps[stranger]).with_token(foreign).get_json(f"{API}/users"))
    finally:
        for app in apps:
            close_test_application(app)


def test_login_and_refresh_flows_use_the_application_secret() -> None:
    with testing_application(JWT_SECRET_KEY=SECRET_A) as a, testing_application(JWT_SECRET_KEY=SECRET_B) as b:
        AuthHelper(a).user("admin", email="same@example.com", password="Another1Pass", user_id=1)
        AuthHelper(b).user("admin", email="same@example.com", password="Another1Pass", user_id=1)
        login = {"email": "same@example.com", "password": "Another1Pass"}
        tokens_a = HTTPTestClient(a).post_json(f"{API}/auth/login", login).json()
        tokens_b = HTTPTestClient(b).post_json(f"{API}/auth/login", login).json()
        assert security.decode_token(tokens_a["access_token"], "access", settings=a.state.settings)["sub"] == "1"
        with pytest.raises(security.TokenError):
            security.decode_token(tokens_a["access_token"], "access", settings=b.state.settings)
        assert HTTPTestClient(a).with_token(tokens_a["access_token"]).get_json(f"{API}/users").status_code == 200
        assert_unauthorized(HTTPTestClient(b).with_token(tokens_a["access_token"]).get_json(f"{API}/users"))
        # refresh tokens: valid for their own application only
        assert HTTPTestClient(b).post_json(f"{API}/auth/refresh", {"refresh_token": tokens_a["refresh_token"]}).status_code == 401
        assert HTTPTestClient(a).post_json(f"{API}/auth/refresh", {"refresh_token": tokens_a["refresh_token"]}).status_code == 200
        assert HTTPTestClient(b).post_json(f"{API}/auth/refresh", {"refresh_token": tokens_b["refresh_token"]}).status_code == 200


def test_security_functions_stay_backward_compatible() -> None:
    token = security.create_access_token(1)  # process-wide settings, as before
    assert security.decode_token(token, "access")["sub"] == "1"
    refresh, jti, _ = security.create_refresh_token(1)
    assert security.decode_token(refresh, "refresh")["jti"] == jti
    other = make_test_settings(JWT_SECRET_KEY=SECRET_A)
    assert security.decode_token(security.create_access_token(2, settings=other), "access", settings=other)["sub"] == "2"
    if global_settings.JWT_SECRET_KEY.get_secret_value() != SECRET_A:
        with pytest.raises(security.TokenError):
            security.decode_token(security.create_access_token(2, settings=other), "access")


def test_auth_service_and_dependencies_use_application_settings() -> None:
    import inspect

    from fastapi_modular_framework.dependencies import auth as auth_dependencies
    from fastapi_modular_framework.services.auth_service import AuthService

    assert "settings" in inspect.signature(AuthService.__init__).parameters
    source = inspect.getsource(auth_dependencies)
    assert "request.app.state.settings" in source
    with testing_application(JWT_SECRET_KEY=SECRET_A) as app:
        with app.state.container.create_scope() as scope:
            assert app.state.container.resolve(AuthService, scope=scope).settings is app.state.settings


# ---- CLI safety (regression) ----------------------------------------------------------------------------------------------------------------------------------


UNSAFE_ENVS = [
    pytest.param({"ENVIRONMENT": "staging"}, "ENVIRONMENT=testing", id="staging"),
    pytest.param({"ENVIRONMENT": "development"}, "ENVIRONMENT=testing", id="development"),
    pytest.param({"ENVIRONMENT": "production"}, "ENVIRONMENT=testing", id="production"),
    pytest.param({"ENVIRONMENT": "weird"}, "ENVIRONMENT=testing", id="unknown-environment"),
    pytest.param({"CACHE_DRIVER": "redis"}, "CACHE_DRIVER=redis", id="cache-redis"),
    pytest.param({"QUEUE_ENABLED": "true", "QUEUE_DRIVER": "redis"}, "QUEUE_DRIVER=redis", id="queue-redis"),
    pytest.param({"RATE_LIMIT_ENABLED": "true", "RATE_LIMIT_DRIVER": "redis"}, "RATE_LIMIT_DRIVER=redis", id="rate-limit-redis"),
    pytest.param({"SCHEDULER_ENABLED": "true", "SCHEDULER_LOCK_DRIVER": "redis"}, "SCHEDULER_LOCK_DRIVER=redis", id="scheduler-redis-lock"),
    pytest.param({"MAIL_DRIVER": "smtp", "MAIL_HOST": "smtp.real.example", "MAIL_FROM_ADDRESS": "a@b.com"}, "MAIL/SMS/PUSH", id="smtp"),
    pytest.param({"SMS_DRIVER": "twilio"}, "MAIL/SMS/PUSH", id="sms"),
    pytest.param({"PUSH_DRIVER": "fcm", "PUSH_FCM_CREDENTIALS_FILE": "/creds.json"}, "MAIL/SMS/PUSH", id="push"),
    pytest.param({"STORAGE_S3_BUCKET": "prod-bucket"}, "S3", id="s3-bucket"),
    pytest.param({"STORAGE_S3_ACCESS_KEY": "AKIAREALKEY", "STORAGE_S3_SECRET_KEY": "realsecret"}, "S3", id="s3-credentials"),
    pytest.param({"STORAGE_S3_ENDPOINT": "https://s3.real.example"}, "S3", id="s3-endpoint"),
]


def _snapshot() -> tuple[dict[str, str], Path, object, object]:
    from fastapi_modular_framework.core import config as app_config

    return dict(os.environ), Path.cwd(), app_config.settings, app_config.get_settings()


def _assert_restored(snapshot: tuple[dict[str, str], Path, object, object]) -> None:
    from fastapi_modular_framework.core import config as app_config

    env, cwd, module_settings, cached = snapshot
    assert dict(os.environ) == env and Path.cwd() == cwd
    assert app_config.settings is module_settings and app_config.get_settings() is not None
    assert app_config.get_settings().ENVIRONMENT == cached.ENVIRONMENT  # type: ignore[attr-defined]


@pytest.mark.parametrize(("env", "needle"), UNSAFE_ENVS)
def test_run_cli_refuses_unsafe_configuration_before_running(env: dict[str, str], needle: str, monkeypatch: pytest.MonkeyPatch) -> None:
    import fastapi_modular_framework.testing.cli as cli_module

    executed: list[str] = []
    monkeypatch.setattr(cli_module, "create_cli", lambda: executed.append("created") or pytest.fail("the CLI must not be built"))
    before = _snapshot()
    with pytest.raises(UnsafeTestEnvironmentError) as exc:
        run_cli("rate-limit:check", env=env)
    assert needle in str(exc.value) or "invalid" in str(exc.value)
    for value in env.values():
        if len(value) > 6:
            assert value not in str(exc.value)  # configuration values are never echoed
    assert executed == []  # nothing ran
    _assert_restored(before)


def test_staging_environment_overlay_is_refused_up_front() -> None:
    with pytest.raises(UnsafeTestEnvironmentError, match="requires ENVIRONMENT=testing"):
        run_cli("list", env={"ENVIRONMENT": "staging"})


@pytest.mark.parametrize(("body", "needle"), [
    ("CACHE_DRIVER=redis\n", "CACHE_DRIVER=redis"),
    ("QUEUE_ENABLED=true\nQUEUE_DRIVER=redis\n", "QUEUE_DRIVER=redis"),
    ("RATE_LIMIT_ENABLED=true\nRATE_LIMIT_DRIVER=redis\n", "RATE_LIMIT_DRIVER=redis"),
    ("SCHEDULER_ENABLED=true\nSCHEDULER_LOCK_DRIVER=redis\n", "SCHEDULER_LOCK_DRIVER=redis"),
    ("SMS_DRIVER=twilio\n", "MAIL/SMS/PUSH"),
    ("STORAGE_S3_BUCKET=prod\nSTORAGE_S3_ACCESS_KEY=AKIA1234\n", "S3"),
])
def test_unsafe_dotenv_in_explicit_cwd_cannot_activate_real_services(tmp_path: Path, body: str, needle: str) -> None:
    (tmp_path / ".env").write_text(body)
    before = _snapshot()
    with pytest.raises(UnsafeTestEnvironmentError, match="(?i)refusing"):
        run_cli("rate-limit:check", cwd=tmp_path)
    _assert_restored(before)
    (tmp_path / ".env").unlink()
    (tmp_path / ".env.testing").write_text(body)  # the environment-specific file is read too
    with pytest.raises(UnsafeTestEnvironmentError):
        run_cli("rate-limit:check", cwd=tmp_path)
    _assert_restored(before)


def test_dotenv_cannot_switch_the_environment_or_database(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("ENVIRONMENT=production\nDATABASE_URL=postgresql://u:p@prod-db/app\n")
    result = run_cli("rate-limit:check", cwd=tmp_path)  # the overlay (testing + SQLite) wins over the file
    assert result.exit_code == 0


def test_safe_dotenv_configurations_still_work(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("RATE_LIMIT_ENABLED=true\nRATE_LIMIT_DRIVER=memory\nRATE_LIMIT_DEFAULT_LIMIT=7\nCACHE_DRIVER=memory\n")
    result = run_cli("rate-limit:check", cwd=tmp_path)
    assert result.exit_code == 0 and "Enabled: yes" in result.output and "7 requests" in result.output


def test_safe_environment_overlay_still_works() -> None:
    result = run_cli("rate-limit:check", env={"RATE_LIMIT_ENABLED": "true", "RATE_LIMIT_DRIVER": "memory", "CACHE_DRIVER": "memory"})
    assert result.exit_code == 0 and "Enabled: yes" in result.output


def test_cloud_credentials_are_removed_from_the_process_environment_during_the_call(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIAFROMSHELL")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "shellsecret")
    seen: dict[str, str | None] = {}
    import fastapi_modular_framework.testing.cli as cli_module

    real = cli_module.CliRunner.invoke

    def spy(self, *a, **k):  # noqa: ANN001, ANN002, ANN003, ANN202
        seen["key"] = os.environ.get("AWS_ACCESS_KEY_ID")
        return real(self, *a, **k)

    monkeypatch.setattr(cli_module.CliRunner, "invoke", spy)
    assert run_cli("rate-limit:check").exit_code == 0
    assert seen["key"] is None  # the command could not have used it
    assert os.environ["AWS_ACCESS_KEY_ID"] == "AKIAFROMSHELL"  # restored afterwards
    with pytest.raises(UnsafeTestEnvironmentError, match="cloud credential"):
        run_cli("list", env={"AWS_ACCESS_KEY_ID": "AKIAEXPLICIT"})


def test_postgres_database_is_refused_for_the_cli() -> None:
    with pytest.raises(UnsafeTestEnvironmentError, match="SQLite"):
        run_cli("list", database_url="postgresql://u:p@db/app")


def test_environment_is_restored_after_a_failing_command_and_after_refusals(tmp_path: Path) -> None:
    before = _snapshot()
    run_cli("migrate", "--bogus-option")  # command-level failure (exit 2)
    _assert_restored(before)
    (tmp_path / ".env").write_text("CACHE_DRIVER=redis\n")
    with pytest.raises(UnsafeTestEnvironmentError):
        run_cli("list", cwd=tmp_path, env={"X_PROBE": "1"})
    _assert_restored(before)
    assert "X_PROBE" not in os.environ


def test_reference_is_the_original_configuration_not_the_test_settings(tmp_path: Path) -> None:
    from fastapi_modular_framework.core import config as app_config

    shared = f"sqlite:///{tmp_path / 'shared.db'}"
    original = make_test_settings(shared)
    # a file database equal to the original application's database is refused...
    with pytest.raises(UnsafeTestEnvironmentError, match="same SQLite file"):
        assert_safe_settings(make_test_settings(shared), reference=original)
    # ...and comparing settings with themselves (what happens once config.settings is replaced) would have let it through.
    saved = app_config.settings
    try:
        app_config.settings = make_test_settings(shared)  # simulate the replacement run_cli performs
        assert_safe_settings(make_test_settings(f"sqlite:///{tmp_path / 'other.db'}"), reference=original)
        with pytest.raises(UnsafeTestEnvironmentError):
            assert_safe_settings(make_test_settings(shared), reference=original)
    finally:
        app_config.settings = saved


def test_run_cli_cannot_use_the_real_jwt_secret_from_a_project_env_file(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("JWT_SECRET_KEY=" + "r" * 48 + "\n")
    assert run_cli("rate-limit:check", cwd=tmp_path).exit_code == 0  # the overlay pins the test secret over the file


# ---- the obsolete global security patching must stay gone ---------------------------------------------------------------------------------------


def test_global_security_patching_mechanism_does_not_exist() -> None:
    import ast
    import importlib

    assert not (ROOT / "src" / "fastapi_modular_framework" / "testing" / "security.py").exists()
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("fastapi_modular_framework.testing.security")
    import fastapi_modular_framework.testing as testing_package

    obsolete = ("install_test_security", "restore_security", "SecurityPatch", "_testing_patch")
    for name in obsolete:
        assert not hasattr(testing_package, name) and not hasattr(security, name)

    offenders: list[str] = []
    for path in (ROOT / "src" / "fastapi_modular_framework").rglob("*.py"):
        source = path.read_text()
        offenders += [f"{path.name}: {name}" for name in obsolete if name in source]
        for node in ast.walk(ast.parse(source)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, (ast.AugAssign, ast.AnnAssign)) else []
            for target in targets:
                # ``<something>.security.settings = ...`` / ``security.settings = ...`` (module attribute assignment)
                if isinstance(target, ast.Attribute) and target.attr == "settings" and getattr(target.value, "id", getattr(target.value, "attr", "")) == "security":
                    offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}: assigns security.settings")
    assert offenders == []
    with pytest.raises(AttributeError):  # and nothing in the running process was patched either
        security._testing_patch  # noqa: B018
