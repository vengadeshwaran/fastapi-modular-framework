"""Tests for per-application database engines, sessions and disposal."""

from pathlib import Path
from unittest.mock import patch

from fastapi import APIRouter, Depends
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from fastapi_modular_framework.core.application import create_application
from fastapi_modular_framework.core.database import check_database_connection
from fastapi_modular_framework.database.session import create_db_engine, get_db
from fastapi_modular_framework.providers.database import DatabaseServiceProvider
from tests.helpers import make_settings


def _sqlite_settings(path: Path, **kw: object):  # type: ignore[no-untyped-def]
    return make_settings(DATABASE_URL=SecretStr(f"sqlite:///{path}"), **kw)


def _app_with_probe(settings):  # type: ignore[no-untyped-def]
    app = create_application(settings)
    router = APIRouter()

    @router.post("/_items/{name}")
    def add(name: str, db: Session = Depends(get_db)) -> dict[str, str]:
        db.execute(text("CREATE TABLE IF NOT EXISTS items (name TEXT)"))
        db.execute(text("INSERT INTO items VALUES (:n)"), {"n": name})
        db.commit()
        return {"ok": name}

    @router.get("/_items")
    def items(db: Session = Depends(get_db)) -> list[str]:
        db.execute(text("CREATE TABLE IF NOT EXISTS items (name TEXT)"))
        return [r[0] for r in db.execute(text("SELECT name FROM items"))]

    app.include_router(router)
    return app


def test_no_engine_is_created_at_bootstrap(tmp_path: Path) -> None:
    app = create_application(_sqlite_settings(tmp_path / "a.db"))
    provider = next(
        p for p in app.state.providers.providers if isinstance(p, DatabaseServiceProvider)
    )
    assert provider._engine is None  # noqa: SLF001
    assert not (tmp_path / "a.db").exists()


def test_import_creates_no_global_engine() -> None:
    import fastapi_modular_framework.database.session as session_module

    assert not hasattr(session_module, "engine")
    assert not hasattr(session_module, "SessionLocal")


def test_two_apps_use_independent_databases(tmp_path: Path) -> None:
    app_a = _app_with_probe(_sqlite_settings(tmp_path / "a.db"))
    app_b = _app_with_probe(_sqlite_settings(tmp_path / "b.db"))
    client_a, client_b = TestClient(app_a), TestClient(app_b)

    client_a.post("/_items/only-in-a")
    client_b.post("/_items/only-in-b")

    assert client_a.get("/_items").json() == ["only-in-a"]
    assert client_b.get("/_items").json() == ["only-in-b"]

    engine_a = app_a.state.container.resolve(Engine)
    engine_b = app_b.state.container.resolve(Engine)
    assert engine_a is not engine_b
    assert str(engine_a.url).endswith("a.db") and str(engine_b.url).endswith("b.db")
    assert app_a.state.container.resolve(sessionmaker) is not app_b.state.container.resolve(
        sessionmaker
    )


def test_postgres_settings_use_pool_options_and_secret_is_not_in_repr() -> None:
    engine = create_db_engine(make_settings(DATABASE_PASSWORD=SecretStr("pw-123")))
    try:
        assert engine.pool.size() == 5  # type: ignore[attr-defined]
        assert "pw-123" not in repr(engine)
    finally:
        engine.dispose()


def test_request_session_is_closed_after_request(tmp_path: Path) -> None:
    app = _app_with_probe(_sqlite_settings(tmp_path / "a.db"))
    seen: list[Session] = []

    @app.get("/_session")
    def grab(db: Session = Depends(get_db)) -> dict[str, bool]:
        seen.append(db)
        db.execute(text("SELECT 1"))
        return {"in_transaction": db.in_transaction()}

    client = TestClient(app)
    assert client.get("/_session").json() == {"in_transaction": True}
    assert not seen[0].in_transaction()  # closed -> transaction released


def test_get_db_override_still_supported(tmp_path: Path) -> None:
    app = _app_with_probe(_sqlite_settings(tmp_path / "a.db"))
    marker: list[str] = []

    def fake_get_db():  # type: ignore[no-untyped-def]
        marker.append("fake")
        yield None

    @app.get("/_fake_db")
    def uses(db: object = Depends(get_db)) -> dict[str, bool]:
        return {"is_none": db is None}

    app.dependency_overrides[get_db] = fake_get_db
    assert TestClient(app).get("/_fake_db").json() == {"is_none": True}
    assert marker == ["fake"]


def test_shutdown_disposes_only_that_apps_engine(tmp_path: Path) -> None:
    app_a = _app_with_probe(_sqlite_settings(tmp_path / "a.db"))
    app_b = _app_with_probe(_sqlite_settings(tmp_path / "b.db"))
    engine_a = app_a.state.container.resolve(Engine)
    engine_b = app_b.state.container.resolve(Engine)

    with patch.object(engine_a, "dispose") as dispose_a, patch.object(
        engine_b, "dispose"
    ) as dispose_b:
        with TestClient(app_a) as client:  # lifespan startup/shutdown
            client.get("/_items")
            dispose_a.assert_not_called()
        dispose_a.assert_called_once()
        dispose_b.assert_not_called()


def test_shutdown_without_engine_use_does_not_create_one(tmp_path: Path) -> None:
    app = create_application(_sqlite_settings(tmp_path / "a.db"))
    with TestClient(app):
        pass
    provider = next(
        p for p in app.state.providers.providers if isinstance(p, DatabaseServiceProvider)
    )
    assert provider._engine is None  # noqa: SLF001


def test_disposed_engine_releases_pool_connections(tmp_path: Path) -> None:
    app = _app_with_probe(_sqlite_settings(tmp_path / "a.db"))
    with TestClient(app) as client:
        client.get("/_items")
        engine = app.state.container.resolve(Engine)
        assert engine.pool.checkedin() >= 1  # type: ignore[attr-defined]
    assert engine.pool.checkedin() == 0  # type: ignore[attr-defined]


def test_check_database_connection_uses_given_engine(tmp_path: Path) -> None:
    engine = create_db_engine(_sqlite_settings(tmp_path / "a.db"))
    assert check_database_connection(engine) is True
    engine.dispose()
    bad = create_db_engine(_sqlite_settings(tmp_path / "missing" / "x.db"))
    assert check_database_connection(bad) is False
    bad.dispose()
