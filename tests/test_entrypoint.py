"""Tests for the canonical application entry point."""

from pathlib import Path

from fastapi import FastAPI

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_app_main_exposes_bootstrapped_application() -> None:
    from fastapi_modular_framework.main import app
    from fastapi_modular_framework.providers import PROVIDERS

    assert isinstance(app, FastAPI)
    assert app.state.container is not None
    assert len(app.state.providers.providers) == len(PROVIDERS)


def test_app_main_only_delegates_to_create_application() -> None:
    source = (PROJECT_ROOT / "src" / "fastapi_modular_framework" / "main.py").read_text()
    assert "create_application()" in source
    assert "FastAPI(" not in source
    assert "include_router" not in source


def test_no_second_independent_application_at_project_root() -> None:
    root_main = PROJECT_ROOT / "main.py"
    if root_main.exists():  # allowed only as a thin re-export of the canonical app
        source = root_main.read_text()
        assert "from fastapi_modular_framework.main import app" in source
        assert "FastAPI(" not in source


def test_uvicorn_import_string_resolves_to_canonical_app() -> None:
    from uvicorn.importer import import_from_string

    from fastapi_modular_framework.main import app

    assert import_from_string("fastapi_modular_framework.main:app") is app


def test_root_main_reexports_the_same_application_object() -> None:
    from uvicorn.importer import import_from_string

    assert (PROJECT_ROOT / "main.py").read_text() == (
        'from fastapi_modular_framework.main import app\n\n__all__ = ["app"]\n'
    )
    assert import_from_string("main:app") is import_from_string("fastapi_modular_framework.main:app")
