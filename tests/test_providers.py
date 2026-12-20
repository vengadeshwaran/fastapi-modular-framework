"""Tests for the service provider registry and lifecycle."""

from fastapi import FastAPI
import pytest

from fastapi_modular_framework.framework.container import Container
from fastapi_modular_framework.framework.provider import ProviderError, ProviderRegistry, ServiceProvider
from tests.helpers import make_settings


class Recorder:
    events: list[str]


def _make(name: str, events: list[str], resolves: type | None = None) -> type[ServiceProvider]:
    class _Provider(ServiceProvider):
        def register(self) -> None:
            events.append(f"{name}.register")
            self.container.instance(name, name)

        def boot(self) -> None:
            events.append(f"{name}.boot")
            if resolves is not None:
                events.append(f"{name}.sees:{self.container.resolve('first')}")

    _Provider.__name__ = name
    return _Provider


def _registry(*classes: type[ServiceProvider]) -> tuple[ProviderRegistry, Container]:
    app, container, settings = FastAPI(), Container(), make_settings()
    registry = ProviderRegistry()
    registry.add_all(cls(app, container, settings) for cls in classes)
    return registry, container


def test_all_registers_run_before_any_boot_in_order() -> None:
    events: list[str] = []
    registry, _ = _registry(_make("first", events), _make("second", events))
    registry.register_all()
    registry.boot_all()
    assert events == ["first.register", "second.register", "first.boot", "second.boot"]


def test_boot_can_resolve_services_from_later_providers() -> None:
    events: list[str] = []
    registry, container = _registry(
        _make("zeroth", events, resolves=str), _make("first", events)
    )
    registry.register_all()
    registry.boot_all()
    assert "zeroth.sees:first" in events
    assert container.resolve("zeroth") == "zeroth"


def test_duplicate_provider_rejected() -> None:
    events: list[str] = []
    cls = _make("dup", events)
    registry, container = _registry(cls)
    with pytest.raises(ProviderError, match="already registered"):
        registry.add(cls(FastAPI(), container, make_settings()))


def test_boot_before_register_rejected() -> None:
    registry, _ = _registry(_make("x", []))
    with pytest.raises(ProviderError, match="register_all"):
        registry.boot_all()


def test_phases_cannot_run_twice_and_adding_after_register_rejected() -> None:
    events: list[str] = []
    registry, container = _registry(_make("x", events))
    registry.register_all()
    with pytest.raises(ProviderError):
        registry.register_all()
    with pytest.raises(ProviderError, match="already registered"):
        registry.add(_make("late", events)(FastAPI(), container, make_settings()))
    registry.boot_all()
    with pytest.raises(ProviderError):
        registry.boot_all()


def test_shutdown_runs_in_reverse_order_and_survives_failures() -> None:
    events: list[str] = []

    def make(name: str, fail: bool = False) -> type[ServiceProvider]:
        class _P(ServiceProvider):
            def register(self) -> None: ...

            def shutdown(self) -> None:
                events.append(name)
                if fail:
                    raise RuntimeError("boom")

        _P.__name__ = name
        return _P

    registry, _ = _registry(make("a"), make("b", fail=True), make("c"))
    registry.shutdown_all()  # before boot: no-op
    assert events == []
    registry.register_all()
    registry.boot_all()
    registry.shutdown_all()
    registry.shutdown_all()  # idempotent
    assert events == ["c", "b", "a"]
