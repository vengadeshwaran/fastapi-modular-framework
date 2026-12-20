"""Tests for the dependency injection container."""

import pytest

from fastapi_modular_framework.framework.container import (
    CircularDependencyError,
    Container,
    ContainerError,
    Lifetime,
    NotRegisteredError,
    ScopeRequiredError,
)


class Repo:
    pass


class Service:
    def __init__(self, repo: Repo) -> None:
        self.repo = repo


class A:
    def __init__(self, b: "B") -> None:
        self.b = b


class B:
    def __init__(self, a: A) -> None:
        self.a = a


def test_singleton_returns_same_instance() -> None:
    c = Container()
    c.singleton(Repo, lambda r: Repo())
    assert c.resolve(Repo) is c.resolve(Repo)


def test_transient_returns_new_instance_each_time() -> None:
    c = Container()
    c.transient(Repo, lambda r: Repo())
    assert c.resolve(Repo) is not c.resolve(Repo)


def test_scoped_is_shared_within_scope_and_distinct_across_scopes() -> None:
    c = Container()
    c.scoped(Repo, lambda r: Repo())
    with c.create_scope() as s1, c.create_scope() as s2:
        assert c.resolve(Repo, s1) is c.resolve(Repo, s1)
        assert c.resolve(Repo, s1) is not c.resolve(Repo, s2)


def test_scoped_without_scope_raises_meaningful_error() -> None:
    c = Container()
    c.scoped(Repo, lambda r: Repo())
    with pytest.raises(ScopeRequiredError, match="Repo"):
        c.resolve(Repo)


def test_singleton_cannot_capture_scoped_dependency() -> None:
    c = Container()
    c.scoped(Repo, lambda r: Repo())
    c.singleton(Service, lambda r: Service(r.resolve(Repo)))
    with c.create_scope() as scope, pytest.raises(ScopeRequiredError, match="Service"):
        c.resolve(Service, scope)


def test_dependencies_are_resolved_through_factories() -> None:
    c = Container()
    c.scoped(Repo, lambda r: Repo())
    c.scoped(Service, lambda r: Service(r.resolve(Repo)))
    with c.create_scope() as scope:
        service = c.resolve(Service, scope)
        assert service.repo is c.resolve(Repo, scope)


def test_circular_dependency_is_detected_with_path() -> None:
    c = Container()
    c.transient(A, lambda r: A(r.resolve(B)))
    c.transient(B, lambda r: B(r.resolve(A)))
    with pytest.raises(CircularDependencyError, match="A -> B -> A"):
        c.resolve(A)


def test_unregistered_token_error_names_requirer() -> None:
    c = Container()
    c.transient(Service, lambda r: Service(r.resolve(Repo)))
    with pytest.raises(NotRegisteredError, match="Repo.*required by Service"):
        c.resolve(Service)


def test_duplicate_registration_rejected_unless_replace() -> None:
    c = Container()
    c.singleton(Repo, lambda r: Repo())
    with pytest.raises(ContainerError, match="already registered"):
        c.singleton(Repo, lambda r: Repo())
    c.singleton(Repo, lambda r: Repo(), replace=True)


def test_override_and_restore() -> None:
    c = Container()
    c.singleton(Repo, lambda r: Repo())
    original = c.resolve(Repo)
    fake = Repo()
    with c.overriding(Repo, instance=fake):
        assert c.resolve(Repo) is fake
    assert c.resolve(Repo) is original


def test_override_requires_exactly_one_source() -> None:
    c = Container()
    with pytest.raises(ContainerError):
        c.override(Repo)


def test_clear_overrides() -> None:
    c = Container()
    c.singleton(Repo, lambda r: Repo())
    c.override(Repo, instance="fake")
    c.clear_overrides()
    assert isinstance(c.resolve(Repo), Repo)


def test_generator_factory_cleanup_runs_when_scope_closes() -> None:
    events: list[str] = []

    def factory(_):  # type: ignore[no-untyped-def]
        events.append("open")
        yield Repo()
        events.append("close")

    c = Container()
    c.bind(Repo, factory, Lifetime.SCOPED)
    with c.create_scope() as scope:
        c.resolve(Repo, scope)
        assert events == ["open"]
    assert events == ["open", "close"]


def test_string_tokens_and_has() -> None:
    c = Container()
    c.instance("greeting", "hello")
    assert c.has("greeting")
    assert c.resolve("greeting") == "hello"


# ---- concurrency & scope lifecycle ---------------------------------------

import threading  # noqa: E402
import time  # noqa: E402
from concurrent.futures import ThreadPoolExecutor  # noqa: E402

from fastapi_modular_framework.framework.container import ScopeClosedError  # noqa: E402

THREADS = 24


def _run_concurrently(fn, n: int = THREADS):  # type: ignore[no-untyped-def]
    barrier = threading.Barrier(n)

    def task() -> object:
        barrier.wait()
        return fn()

    with ThreadPoolExecutor(max_workers=n) as pool:
        return [f.result() for f in [pool.submit(task) for _ in range(n)]]


def test_concurrent_scoped_resolution_builds_exactly_one_instance() -> None:
    created: list[Repo] = []

    def slow_factory(_):  # type: ignore[no-untyped-def]
        time.sleep(0.05)  # widen the race window
        created.append(Repo())
        return created[-1]

    c = Container()
    c.scoped(Repo, slow_factory)
    with c.create_scope() as scope:
        results = _run_concurrently(lambda: c.resolve(Repo, scope))
    assert len(created) == 1
    assert all(r is created[0] for r in results)


def test_concurrent_nested_scoped_dependencies_are_consistent() -> None:
    counts = {"repo": 0, "service": 0}

    def repo_factory(_):  # type: ignore[no-untyped-def]
        counts["repo"] += 1
        time.sleep(0.02)
        return Repo()

    def service_factory(r):  # type: ignore[no-untyped-def]
        counts["service"] += 1
        return Service(r.resolve(Repo))

    c = Container()
    c.scoped(Repo, repo_factory)
    c.scoped(Service, service_factory)
    with c.create_scope() as scope:
        services = _run_concurrently(lambda: c.resolve(Service, scope))
    assert counts == {"repo": 1, "service": 1}
    assert len({id(s) for s in services}) == 1


def test_concurrent_scopes_do_not_share_instances_or_block_each_other() -> None:
    c = Container()
    c.scoped(Repo, lambda r: Repo())

    def one_request() -> Repo:
        with c.create_scope() as scope:
            return c.resolve(Repo, scope)

    results = _run_concurrently(one_request)
    assert len({id(r) for r in results}) == THREADS


def test_concurrent_singleton_resolution_builds_once() -> None:
    created: list[Repo] = []

    def factory(_):  # type: ignore[no-untyped-def]
        time.sleep(0.05)
        created.append(Repo())
        return created[-1]

    c = Container()
    c.singleton(Repo, factory)
    results = _run_concurrently(lambda: c.resolve(Repo))
    assert len(created) == 1 and all(r is created[0] for r in results)


def test_resolving_from_closed_scope_is_rejected() -> None:
    c = Container()
    c.scoped(Repo, lambda r: Repo())
    scope = c.create_scope()
    c.resolve(Repo, scope)
    scope.close()
    assert scope.closed
    with pytest.raises(ScopeClosedError, match="closed"):
        c.resolve(Repo, scope)


def test_scope_cleanup_runs_exactly_once_even_when_closed_concurrently() -> None:
    cleanups: list[str] = []

    def factory(_):  # type: ignore[no-untyped-def]
        try:
            yield Repo()
        finally:
            cleanups.append("closed")

    c = Container()
    c.bind(Repo, factory, Lifetime.SCOPED)
    scope = c.create_scope()
    c.resolve(Repo, scope)
    _run_concurrently(scope.close)
    scope.close()
    with scope:  # context-manager exit on an already closed scope
        pass
    assert cleanups == ["closed"]


def test_generator_cleanup_order_is_reverse_of_creation() -> None:
    order: list[str] = []

    def gen_factory(name: str):  # type: ignore[no-untyped-def]
        def factory(r):  # type: ignore[no-untyped-def]
            if name == "outer":
                r.resolve("inner")
            order.append(f"open:{name}")
            try:
                yield name
            finally:
                order.append(f"close:{name}")

        return factory

    c = Container()
    c.bind("inner", gen_factory("inner"), Lifetime.SCOPED)
    c.bind("outer", gen_factory("outer"), Lifetime.SCOPED)
    with c.create_scope() as scope:
        c.resolve("outer", scope)
    assert order == ["open:inner", "open:outer", "close:outer", "close:inner"]


def test_failing_cleanup_does_not_prevent_other_cleanups() -> None:
    cleaned: list[str] = []

    def bad(_):  # type: ignore[no-untyped-def]
        yield "bad"
        raise RuntimeError("cleanup failed")

    def good(_):  # type: ignore[no-untyped-def]
        yield "good"
        cleaned.append("good")

    c = Container()
    c.bind("good", good, Lifetime.SCOPED)
    c.bind("bad", bad, Lifetime.SCOPED)
    with c.create_scope() as scope:
        c.resolve("good", scope)
        c.resolve("bad", scope)
    assert cleaned == ["good"]


def test_resolve_racing_with_close_never_leaks_uncleaned_resources() -> None:
    opened: list[int] = []
    closed: list[int] = []

    def factory(_):  # type: ignore[no-untyped-def]
        opened.append(1)
        try:
            yield object()
        finally:
            closed.append(1)

    c = Container()
    c.bind(Repo, factory, Lifetime.SCOPED)
    scope = c.create_scope()
    barrier = threading.Barrier(2)

    def resolver() -> None:
        barrier.wait()
        try:
            c.resolve(Repo, scope)
        except ScopeClosedError:
            pass

    def closer() -> None:
        barrier.wait()
        scope.close()

    threads = [threading.Thread(target=resolver), threading.Thread(target=closer)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(opened) == len(closed)


def test_singleton_generator_cleanup_runs_on_container_close() -> None:
    events: list[str] = []

    def factory(_):  # type: ignore[no-untyped-def]
        events.append("open")
        yield Repo()
        events.append("close")

    c = Container()
    c.singleton(Repo, factory)
    first = c.resolve(Repo)
    assert c.resolve(Repo) is first and events == ["open"]
    c.close()
    c.close()
    assert events == ["open", "close"]


def test_transient_generator_factory_is_rejected() -> None:
    def factory(_):  # type: ignore[no-untyped-def]
        yield Repo()

    c = Container()
    c.bind(Repo, factory, Lifetime.TRANSIENT)
    with pytest.raises(ContainerError, match="transient"):
        c.resolve(Repo)
