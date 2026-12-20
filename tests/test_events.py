"""Tests for STEP 7 Phase 2: events, listeners, dispatcher, discovery, provider, CLI."""

import ast
import asyncio
from collections.abc import Generator
from dataclasses import FrozenInstanceError, dataclass
import importlib.util
import logging
from pathlib import Path
import sys
import textwrap
import threading
from typing import Any
import uuid

from fastapi import Depends
from fastapi.testclient import TestClient
from pydantic import ValidationError
import pytest
from typer.testing import CliRunner

from fastapi_modular_framework.cache import CacheManager
from fastapi_modular_framework.cli.main import create_cli
from fastapi_modular_framework.core.application import create_application
from fastapi_modular_framework.events import (
    DispatchResult,
    DuplicateListenerError,
    Event,
    EventContextError,
    EventDispatcher,
    EventDispatcherClosedError,
    InvalidEventError,
    InvalidEventNameError,
    InvalidListenerError,
    ListenerDiscoveryError,
    ListenerResolutionError,
    ShouldQueue,
)
from fastapi_modular_framework.events.discovery import discover_listeners
from fastapi_modular_framework.events.naming import derive_event_name, event_name_of, matches, validate_pattern
from fastapi_modular_framework.events.registry import ListenerRegistry
from fastapi_modular_framework.framework.container import Container
from fastapi_modular_framework.framework.integration import inject
from fastapi_modular_framework.providers import PROVIDERS
from fastapi_modular_framework.providers.events import EventServiceProvider
from tests.helpers import make_settings

runner = CliRunner()
REAL_ROOT = Path(__file__).resolve().parents[1]


# ---- sample events / listeners -----------------------------------------------------------------


@dataclass(frozen=True)
class UserRegistered(Event):
    user_id: int
    email: str


class UserDeleted(Event):
    def __init__(self, user_id: int) -> None:
        self.user_id = user_id


class OrderPaymentFailed(Event):
    event_name = "billing.payment_failed"


class PlainEvent:  # no inheritance needed
    def __init__(self, value: int) -> None:
        self.value = value


class AdminRegistered(UserRegistered):
    pass


class Recorder:
    """Shared list so tests can see what ran, in order."""

    def __init__(self) -> None:
        self.calls: list[str] = []


def make_dispatcher(**kwargs: Any) -> tuple[EventDispatcher, Container, Recorder]:
    container = Container()
    recorder = Recorder()
    container.instance(Recorder, recorder)
    return EventDispatcher(container, **kwargs), container, recorder


def run(coro: Any) -> Any:
    return asyncio.run(coro)


class SyncListener:
    def __init__(self, recorder: Recorder) -> None:
        self.recorder = recorder

    def handle(self, event: Any) -> None:
        self.recorder.calls.append("sync")


class AsyncListener:
    def __init__(self, recorder: Recorder) -> None:
        self.recorder = recorder

    async def handle(self, event: Any) -> None:
        await asyncio.sleep(0)
        self.recorder.calls.append("async")


class BoomListener:
    def handle(self, event: Any) -> None:
        raise RuntimeError("secret-payload-value boom")


class AfterBoomListener:
    def __init__(self, recorder: Recorder) -> None:
        self.recorder = recorder

    def handle(self, event: Any) -> None:
        self.recorder.calls.append("after")


@pytest.fixture(autouse=True)
def restore_logging_state() -> Generator[None, None, None]:
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    yield
    root.handlers[:] = handlers
    root.setLevel(level)


# ---- naming ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("cls", "expected"),
    [
        ("UserRegistered", "user.registered"),
        ("OrderPaymentFailed", "order.payment_failed"),
        ("Started", "started"),
        ("HTTPError", "http.error"),
        ("Order2Created", "order2.created"),
    ],
)
def test_event_name_derivation(cls: str, expected: str) -> None:
    assert derive_event_name(cls) == expected


def test_event_name_of_instances_classes_and_overrides() -> None:
    assert event_name_of(UserRegistered(1, "a@b.c")) == "user.registered"
    assert event_name_of(UserRegistered) == "user.registered"
    assert event_name_of(OrderPaymentFailed()) == "billing.payment_failed"
    assert event_name_of(PlainEvent(1)) == "plain.event"  # plain objects work too


@pytest.mark.parametrize("name", ["Bad", "a..b", "a.", ".a", "a b", "a-b", "1a", "x" * 101, "a.b.c.d.e.f.g"])
def test_invalid_event_names_rejected_at_class_definition(name: str) -> None:
    with pytest.raises(InvalidEventNameError):

        class Bad(Event):
            event_name = name


@pytest.mark.parametrize(
    ("pattern", "name", "expected"),
    [
        ("user.*", "user.registered", True),
        ("user.*", "user.deleted", True),
        ("user.*", "order.created", False),
        ("user.*", "user", False),
        ("user.*", "user.profile.updated", False),  # '*' is one segment
        ("user.**", "user.profile.updated", True),
        ("user.**", "user.registered", True),
        ("user.**", "user", False),
        ("**", "anything.at.all", True),
        ("**", "x", True),
        ("*", "x", True),
        ("*", "x.y", False),
        ("*.registered", "user.registered", True),
        ("*.registered", "user.deleted", False),
        ("user.registered", "user.registered", True),
        ("user.registered", "user.registered2", False),
        ("a.*.c", "a.b.c", True),
        ("a.*.c", "a.b.d", False),
        ("user.*", "users.registered", False),
    ],
)
def test_wildcard_matching(pattern: str, name: str, expected: bool) -> None:
    assert matches(validate_pattern(pattern), name) is expected


@pytest.mark.parametrize("pattern", ["", "user.**.x", "us*er.x", "User.*", "user.[a-z]", "user.?", "a b", "a.b.c.d.e.f.g"])
def test_invalid_patterns_rejected(pattern: str) -> None:
    with pytest.raises(InvalidEventNameError):
        validate_pattern(pattern)


# ---- event classes ------------------------------------------------------------------------------------


def test_event_construction_payload_and_isolation() -> None:
    a = UserRegistered(user_id=1, email="a@example.com")
    b = UserRegistered(user_id=2, email="b@example.com")
    assert (a.user_id, a.email) == (1, "a@example.com")
    assert a != b and a is not b
    with pytest.raises(FrozenInstanceError):
        a.user_id = 9  # type: ignore[misc]
    plain = UserDeleted(5)
    other = UserDeleted(6)
    plain.user_id = 7  # plain events are ordinary objects ...
    assert other.user_id == 6  # ... and never share state


def test_event_subclass_gets_its_own_name_and_repr_hides_payload() -> None:
    assert UserRegistered.event_name == "user.registered"
    assert UserDeleted.event_name == "user.deleted"
    assert AdminRegistered.event_name == "admin.registered"
    event = UserDeleted(42)
    assert "42" not in repr(event) and "user_id" in repr(event)


def test_event_base_does_not_require_framework_objects() -> None:
    assert Event.__mro__ == (Event, object)


# ---- registry / dispatcher: registration --------------------------------------------------------------------


def test_listen_dispatch_and_result() -> None:
    dispatcher, container, rec = make_dispatcher()
    dispatcher.listen(UserRegistered, SyncListener)
    result = run(dispatcher.dispatch(UserRegistered(1, "a@b.c")))
    assert isinstance(result, DispatchResult) and result.ok
    assert result.event_name == "user.registered"
    assert result.handled == (f"{SyncListener.__module__}.SyncListener",)
    assert rec.calls == ["sync"]


def test_unknown_event_is_a_quiet_noop() -> None:
    dispatcher, _, rec = make_dispatcher()
    result = run(dispatcher.dispatch(UserRegistered(1, "x")))
    assert result.ok and result.handled == () and not result.skipped
    assert rec.calls == []
    assert dispatcher.has_listeners(UserRegistered) is False


def test_multiple_listeners_run_in_registration_order() -> None:
    dispatcher, _, rec = make_dispatcher()
    order: list[int] = []
    for i in range(5):
        dispatcher.listen(PlainEvent, lambda e, i=i: order.append(i))
    run(dispatcher.dispatch(PlainEvent(1)))
    assert order == [0, 1, 2, 3, 4]


def test_priority_orders_listeners_across_all_subscription_kinds() -> None:
    dispatcher, _, _ = make_dispatcher()
    order: list[str] = []
    dispatcher.listen("user.*", lambda e: order.append("pattern-0"))
    dispatcher.listen(UserRegistered, lambda e: order.append("class-10"), priority=10)
    dispatcher.listen("user.registered", lambda e: order.append("name-5"), priority=5)
    dispatcher.listen(UserRegistered, lambda e: order.append("class-0"))
    dispatcher.listen("**", lambda e: order.append("all--1"), priority=-1)
    run(dispatcher.dispatch(UserRegistered(1, "x")))
    assert order == ["class-10", "name-5", "pattern-0", "class-0", "all--1"]


def test_duplicate_registration_is_rejected() -> None:
    dispatcher, _, _ = make_dispatcher()
    dispatcher.listen(UserRegistered, SyncListener)
    with pytest.raises(DuplicateListenerError):
        dispatcher.listen(UserRegistered, SyncListener)
    dispatcher.listen("user.*", SyncListener)  # different subscription: fine
    with pytest.raises(DuplicateListenerError):
        dispatcher.listen("user.*", SyncListener)
    fn = lambda e: None  # noqa: E731
    dispatcher.listen(PlainEvent, fn)
    with pytest.raises(DuplicateListenerError):
        dispatcher.listen(PlainEvent, fn)
    assert len(dispatcher.registered()) == 3


def test_remove_listeners() -> None:
    dispatcher, _, rec = make_dispatcher()
    dispatcher.listen(UserRegistered, SyncListener)
    dispatcher.listen(UserRegistered, AsyncListener)
    assert dispatcher.forget(UserRegistered, SyncListener) == 1
    run(dispatcher.dispatch(UserRegistered(1, "x")))
    assert rec.calls == ["async"]
    assert dispatcher.forget(UserRegistered) == 1  # all remaining
    assert dispatcher.forget(UserRegistered) == 0  # nothing left
    assert dispatcher.forget("user.*") == 0
    assert dispatcher.registered() == ()
    dispatcher.listen(UserRegistered, SyncListener)  # can be registered again after removal


def test_remove_wildcard_and_name_listeners() -> None:
    dispatcher, _, _ = make_dispatcher()
    dispatcher.listen("user.*", SyncListener)
    dispatcher.listen("user.registered", SyncListener)
    assert dispatcher.forget("user.*", SyncListener) == 1
    assert [i.kind for i in dispatcher.registered()] == ["name"]


def test_event_subclasses_reach_base_class_listeners() -> None:
    dispatcher, _, rec = make_dispatcher()
    dispatcher.listen(UserRegistered, SyncListener)
    run(dispatcher.dispatch(AdminRegistered(1, "x")))
    assert rec.calls == ["sync"]  # AdminRegistered is-a UserRegistered


def test_listener_runs_once_even_if_several_subscriptions_match() -> None:
    dispatcher, _, rec = make_dispatcher()
    for sub in (UserRegistered, "user.registered", "user.*", "**"):
        dispatcher.listen(sub, SyncListener)
    run(dispatcher.dispatch(UserRegistered(1, "x")))
    assert rec.calls == ["sync"]


def test_inspection() -> None:
    dispatcher, _, _ = make_dispatcher()
    dispatcher.listen(UserRegistered, SyncListener, priority=3)
    dispatcher.listen("user.*", AsyncListener)
    dispatcher.listen("billing.payment_failed", BoomListener)
    infos = dispatcher.listeners_for(UserRegistered(1, "x"))
    assert [(i.kind, i.priority) for i in infos] == [("class", 3), ("pattern", 0)]
    assert [i.listener.rsplit(".", 1)[1] for i in infos] == ["SyncListener", "AsyncListener"]
    assert dispatcher.has_listeners("user.deleted") is True  # by name, via the wildcard
    assert dispatcher.has_listeners("order.created") is False
    assert dispatcher.has_listeners(OrderPaymentFailed) is True
    assert [i.kind for i in dispatcher.registered()] == ["class", "pattern", "name"]
    assert "listeners=3" in repr(dispatcher)


@pytest.mark.parametrize("listener", [object(), 5, "text", type("NoHandle", (), {})])
def test_invalid_listeners_rejected(listener: Any) -> None:
    dispatcher, _, _ = make_dispatcher()
    with pytest.raises(InvalidListenerError):
        dispatcher.listen(UserRegistered, listener)


@pytest.mark.parametrize("subscription", [None, 5, "", "Bad Name", "user.**.x"])
def test_invalid_subscriptions_rejected(subscription: Any) -> None:
    dispatcher, _, _ = make_dispatcher()
    with pytest.raises((InvalidEventNameError, InvalidListenerError)):
        dispatcher.listen(subscription, SyncListener)


def test_invalid_priority_rejected() -> None:
    dispatcher, _, _ = make_dispatcher()
    for bad in ("1", 1.5, True):
        with pytest.raises(InvalidListenerError):
            dispatcher.listen(UserRegistered, SyncListener, priority=bad)


@pytest.mark.parametrize("bad", [None, UserRegistered, PlainEvent])
def test_dispatch_requires_an_event_instance(bad: Any) -> None:
    dispatcher, _, _ = make_dispatcher()
    with pytest.raises(InvalidEventError):
        run(dispatcher.dispatch(bad))


def test_instance_and_function_listeners() -> None:
    dispatcher, _, rec = make_dispatcher()
    seen: list[int] = []

    class Counter:
        def handle(self, event: PlainEvent) -> None:
            seen.append(event.value)

    async def async_fn(event: PlainEvent) -> None:
        seen.append(event.value * 10)

    dispatcher.listen(PlainEvent, Counter())
    dispatcher.listen(PlainEvent, async_fn)
    dispatcher.listen(PlainEvent, lambda e: seen.append(e.value * 100))
    run(dispatcher.dispatch(PlainEvent(2)))
    assert seen == [2, 20, 200]


def test_registry_is_instance_state() -> None:
    a, b = ListenerRegistry(), ListenerRegistry()
    a.add("x.y", lambda e: None)
    assert len(a) == 1 and len(b) == 0


# ---- execution: sync / async / mixed ----------------------------------------------------------------------------


def test_mixed_sync_and_async_listeners_keep_order() -> None:
    dispatcher, _, rec = make_dispatcher()
    dispatcher.listen(UserRegistered, AsyncListener)
    dispatcher.listen(UserRegistered, SyncListener)
    dispatcher.listen("user.*", lambda e: rec.calls.append("fn"))
    result = run(dispatcher.dispatch(UserRegistered(1, "x")))
    assert rec.calls == ["async", "sync", "fn"] and len(result.handled) == 3


def test_sync_listeners_run_in_a_worker_thread_by_default() -> None:
    dispatcher, _, _ = make_dispatcher()
    threads: dict[str, int] = {}
    dispatcher.listen(PlainEvent, lambda e: threads.__setitem__("threaded", threading.get_ident()))
    dispatcher.listen(
        PlainEvent, lambda e: threads.__setitem__("inline", threading.get_ident()), run_in_thread=False
    )

    async def go() -> int:
        await dispatcher.dispatch(PlainEvent(1))
        return threading.get_ident()

    loop_thread = run(go())
    assert threads["threaded"] != loop_thread  # did not block the loop thread
    assert threads["inline"] == loop_thread


def test_blocking_sync_listener_does_not_stall_the_event_loop() -> None:
    dispatcher, _, _ = make_dispatcher()
    release = threading.Event()
    dispatcher.listen(PlainEvent, lambda e: release.wait(5))

    async def go() -> str:
        task = asyncio.create_task(dispatcher.dispatch(PlainEvent(1)))
        await asyncio.sleep(0.05)  # the loop is still responsive while the listener blocks
        release.set()
        await task
        return "responsive"

    assert run(go()) == "responsive"


def test_dispatch_sync_from_plain_sync_code() -> None:
    dispatcher, _, rec = make_dispatcher()
    dispatcher.listen(UserRegistered, SyncListener)
    dispatcher.listen(UserRegistered, AsyncListener)
    result = dispatcher.dispatch_sync(UserRegistered(1, "x"))
    assert result.ok and rec.calls == ["sync", "async"]


def test_dispatch_sync_inside_a_running_loop_gives_a_clear_error() -> None:
    dispatcher, _, _ = make_dispatcher()

    async def go() -> None:
        dispatcher.dispatch_sync(PlainEvent(1))

    with pytest.raises(EventContextError, match="await dispatcher.dispatch"):
        run(go())


def test_dispatch_sync_works_from_a_sync_fastapi_endpoint() -> None:
    app = create_application(make_settings())
    seen: list[int] = []
    dispatcher = app.state.container.resolve(EventDispatcher)
    dispatcher.listen(PlainEvent, lambda e: seen.append(e.value))

    @app.post("/sync")
    def sync_endpoint(d: EventDispatcher = Depends(inject(EventDispatcher))) -> dict[str, int]:
        return {"handled": len(d.dispatch_sync(PlainEvent(7)).handled)}

    @app.post("/async")
    async def async_endpoint(d: EventDispatcher = Depends(inject(EventDispatcher))) -> dict[str, int]:
        return {"handled": len((await d.dispatch(PlainEvent(8))).handled)}

    with TestClient(app) as client:
        assert client.post("/sync").json() == {"handled": 1}
        assert client.post("/async").json() == {"handled": 1}
    assert seen == [7, 8]


# ---- failures ----------------------------------------------------------------------------------------------------------


def test_continue_policy_runs_remaining_listeners_and_records_the_failure(caplog: pytest.LogCaptureFixture) -> None:
    dispatcher, _, rec = make_dispatcher()
    dispatcher.listen(PlainEvent, BoomListener)
    dispatcher.listen(PlainEvent, AfterBoomListener)
    with caplog.at_level(logging.ERROR):
        result = run(dispatcher.dispatch(PlainEvent(1)))
    assert not result.ok and rec.calls == ["after"]
    (failure,) = result.failures
    assert failure.error_type == "RuntimeError" and isinstance(failure.error, RuntimeError)
    assert failure.listener.endswith("BoomListener")
    assert len(result.handled) == 1


def test_failures_are_logged_with_ids_but_without_the_payload(caplog: pytest.LogCaptureFixture) -> None:
    dispatcher, _, _ = make_dispatcher()
    dispatcher.listen(UserRegistered, BoomListener)
    with caplog.at_level(logging.ERROR):
        run(dispatcher.dispatch(UserRegistered(1, "private@example.com")))
    text = caplog.text
    assert "BoomListener" in text and "user.registered" in text and "RuntimeError" in text
    assert "private@example.com" not in text
    (record,) = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert record.exc_info is not None  # the traceback is preserved for debugging


def test_fail_fast_reraises_the_original_exception_and_stops() -> None:
    dispatcher, _, rec = make_dispatcher(failure_policy="fail_fast")
    dispatcher.listen(PlainEvent, AfterBoomListener, priority=10)
    dispatcher.listen(PlainEvent, BoomListener, priority=5)
    dispatcher.listen(PlainEvent, SyncListener)
    with pytest.raises(RuntimeError, match="boom"):
        run(dispatcher.dispatch(PlainEvent(1)))
    assert rec.calls == ["after"]  # the listener after the failure never ran


def test_failure_policy_can_be_overridden_per_dispatch() -> None:
    dispatcher, _, rec = make_dispatcher(failure_policy="continue")
    dispatcher.listen(PlainEvent, BoomListener)
    dispatcher.listen(PlainEvent, AfterBoomListener)
    with pytest.raises(RuntimeError):
        run(dispatcher.dispatch(PlainEvent(1), failure_policy="fail_fast"))
    assert run(dispatcher.dispatch(PlainEvent(1))).failures
    with pytest.raises(ValueError):
        run(dispatcher.dispatch(PlainEvent(1), failure_policy="explode"))  # type: ignore[arg-type]


def test_invalid_policy_in_constructor() -> None:
    with pytest.raises(ValueError):
        EventDispatcher(Container(), failure_policy="nope")  # type: ignore[arg-type]


def test_async_listener_failure_is_handled_like_sync() -> None:
    dispatcher, _, _ = make_dispatcher()

    async def bad(event: Any) -> None:
        raise ValueError("async boom")

    dispatcher.listen(PlainEvent, bad)
    assert run(dispatcher.dispatch(PlainEvent(1))).failures[0].error_type == "ValueError"
    strict, _, _ = make_dispatcher(failure_policy="fail_fast")
    strict.listen(PlainEvent, bad)
    with pytest.raises(ValueError, match="async boom"):
        run(strict.dispatch(PlainEvent(1)))


def test_base_exceptions_are_never_swallowed() -> None:
    dispatcher, _, rec = make_dispatcher()

    def interrupt(event: Any) -> None:
        raise KeyboardInterrupt

    dispatcher.listen(PlainEvent, interrupt)
    dispatcher.listen(PlainEvent, AfterBoomListener)
    with pytest.raises(KeyboardInterrupt):
        dispatcher.dispatch_sync(PlainEvent(1))
    assert rec.calls == []


def test_a_failing_listener_in_a_request_does_not_leak_internals_to_the_api() -> None:
    app = create_application(make_settings(EVENT_LISTENER_FAILURE_POLICY="fail_fast"))
    app.state.container.resolve(EventDispatcher).listen(PlainEvent, BoomListener)

    @app.post("/fire")
    async def fire(d: EventDispatcher = Depends(inject(EventDispatcher))) -> dict[str, bool]:
        await d.dispatch(PlainEvent(1))
        return {"ok": True}

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.post("/fire")
    assert response.status_code == 500
    assert "secret-payload-value" not in response.text and "Traceback" not in response.text


# ---- dependency injection -----------------------------------------------------------------------------------------------


def test_constructor_injection_from_the_container() -> None:
    dispatcher, container, rec = make_dispatcher()
    dispatcher.listen(UserRegistered, SyncListener)  # needs Recorder, which is bound
    run(dispatcher.dispatch(UserRegistered(1, "x")))
    assert rec.calls == ["sync"]


def test_injection_of_real_framework_services() -> None:
    app = create_application(make_settings())

    class Caching:
        def __init__(self, cache: CacheManager) -> None:
            self.cache = cache

        def handle(self, event: PlainEvent) -> None:
            self.cache.set("seen", event.value)

    dispatcher = app.state.container.resolve(EventDispatcher)
    dispatcher.listen(PlainEvent, Caching)
    run(dispatcher.dispatch(PlainEvent(5)))
    assert app.state.container.resolve(CacheManager).get("seen") == 5


def test_default_parameters_are_used_when_nothing_is_bound() -> None:
    dispatcher, _, _ = make_dispatcher()
    seen: list[str] = []

    class WithDefault:
        def __init__(self, label: str = "dflt") -> None:
            seen.append(label)

        def handle(self, event: Any) -> None: ...

    dispatcher.listen(PlainEvent, WithDefault)
    run(dispatcher.dispatch(PlainEvent(1)))
    assert seen == ["dflt"]


def test_transient_by_default_shared_on_request() -> None:
    dispatcher, _, _ = make_dispatcher()
    created: list[int] = []

    class Tracked:
        def __init__(self) -> None:
            created.append(1)

        def handle(self, event: Any) -> None: ...

    class SharedTracked(Tracked):
        pass

    dispatcher.listen(PlainEvent, Tracked)
    dispatcher.listen(PlainEvent, SharedTracked, shared=True)
    for _ in range(3):
        run(dispatcher.dispatch(PlainEvent(1)))
    assert len(created) == 3 + 1  # Tracked: one per dispatch; SharedTracked: once


def test_container_binding_decides_the_listener_lifetime() -> None:
    dispatcher, container, _ = make_dispatcher()
    built: list[int] = []

    class Bound:
        def __init__(self) -> None:
            built.append(1)

        def handle(self, event: Any) -> None: ...

    container.singleton(Bound, lambda r: Bound())
    dispatcher.listen(PlainEvent, Bound)
    for _ in range(3):
        run(dispatcher.dispatch(PlainEvent(1)))
    assert len(built) == 1


def test_scoped_dependencies_get_one_scope_per_dispatch_and_are_released() -> None:
    dispatcher, container, _ = make_dispatcher()
    events: list[str] = []

    class Session:
        pass

    def session_factory(_: Any) -> Generator[Session, None, None]:
        events.append("open")
        yield Session()
        events.append("close")

    container.scoped(Session, session_factory)

    class UsesSession:
        def __init__(self, session: Session) -> None:
            self.session = session

        def handle(self, event: Any) -> None:
            events.append("handled")

    class AlsoUsesSession(UsesSession):
        pass

    dispatcher.listen(PlainEvent, UsesSession)
    dispatcher.listen(PlainEvent, AlsoUsesSession)
    run(dispatcher.dispatch(PlainEvent(1)))
    assert events == ["open", "handled", "handled", "close"]  # one shared scope, closed after


def test_missing_dependency_continue_policy_records_failure() -> None:
    dispatcher, _, rec = make_dispatcher()

    class Unbound:
        pass

    class NeedsUnbound:
        def __init__(self, dep: Unbound) -> None: ...

        def handle(self, event: Any) -> None: ...

    dispatcher.listen(PlainEvent, NeedsUnbound)
    dispatcher.listen(PlainEvent, SyncListener)
    result = run(dispatcher.dispatch(PlainEvent(1)))
    assert len(result.failures) == 1 and result.failures[0].error_type == "ListenerResolutionError"
    assert rec.calls == ["sync"]  # the rest still ran


def test_missing_dependency_fail_fast_raises_a_clear_error() -> None:
    dispatcher, _, _ = make_dispatcher(failure_policy="fail_fast")

    class Unbound: ...

    class NeedsUnbound:
        def __init__(self, dep: Unbound, untyped) -> None:  # type: ignore[no-untyped-def]
            ...

        def handle(self, event: Any) -> None: ...

    dispatcher.listen(PlainEvent, NeedsUnbound)
    with pytest.raises(ListenerResolutionError) as info:
        run(dispatcher.dispatch(PlainEvent(1)))
    assert "dep" in info.value.message and "Unbound" in info.value.message
    assert "Register it in a service provider" in info.value.message


# ---- queue extension point ------------------------------------------------------------------------------------------------------


class QueuedListener(ShouldQueue):
    queue = "emails"
    ran: list[int] = []

    def handle(self, event: Any) -> None:
        QueuedListener.ran.append(1)


def test_should_queue_listener_is_handed_to_the_queue_when_one_exists() -> None:
    dispatcher, _, _ = make_dispatcher()
    pushed: list[tuple[type, object, str | None]] = []

    class FakeQueue:
        async def enqueue(self, listener: type, event: object, *, queue: str | None) -> None:
            pushed.append((listener, event, queue))

    dispatcher.use_queue(FakeQueue())
    dispatcher.listen(PlainEvent, QueuedListener)
    dispatcher.listen(PlainEvent, SyncListener)
    event = PlainEvent(1)
    result = run(dispatcher.dispatch(event))
    assert pushed == [(QueuedListener, event, "emails")]
    assert result.queued and len(result.handled) == 1  # the normal listener still ran inline


def test_should_queue_listener_runs_inline_with_one_warning_when_no_queue(caplog: pytest.LogCaptureFixture) -> None:
    QueuedListener.ran.clear()
    dispatcher, _, _ = make_dispatcher()
    dispatcher.listen(PlainEvent, QueuedListener)
    with caplog.at_level(logging.WARNING):
        run(dispatcher.dispatch(PlainEvent(1)))
        run(dispatcher.dispatch(PlainEvent(1)))
    assert QueuedListener.ran == [1, 1]  # never silently dropped
    assert caplog.text.count("no queue is configured") == 1


# ---- configuration -----------------------------------------------------------------------------------------------------------------


def test_event_configuration_defaults_and_validation() -> None:
    s = make_settings()
    assert (s.EVENTS_ENABLED, s.EVENT_AUTO_DISCOVERY, s.EVENT_LISTENER_FAILURE_POLICY) == (True, False, "continue")
    assert make_settings(EVENT_LISTENER_FAILURE_POLICY=" FAIL_FAST ").EVENT_LISTENER_FAILURE_POLICY == "fail_fast"
    for bad in ("", "ignore", "retry"):
        with pytest.raises(ValidationError) as info:
            make_settings(EVENT_LISTENER_FAILURE_POLICY=bad)
        assert "EVENT_LISTENER_FAILURE_POLICY" in str(info.value)


def test_event_settings_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVENTS_ENABLED", "false")
    monkeypatch.setenv("EVENT_AUTO_DISCOVERY", "true")
    monkeypatch.setenv("EVENT_LISTENER_FAILURE_POLICY", "fail_fast")
    from fastapi_modular_framework.core.config import Settings
    from pydantic import SecretStr

    s = Settings(_env_file=None, JWT_SECRET_KEY=SecretStr("k" * 40))  # type: ignore[call-arg]
    assert (s.EVENTS_ENABLED, s.EVENT_AUTO_DISCOVERY, s.EVENT_LISTENER_FAILURE_POLICY) == (False, True, "fail_fast")


def test_disabled_events_are_a_noop_but_still_injectable() -> None:
    app = create_application(make_settings(EVENTS_ENABLED=False))
    dispatcher = app.state.container.resolve(EventDispatcher)
    dispatcher.listen(PlainEvent, lambda e: pytest.fail("must not run"))
    result = run(dispatcher.dispatch(PlainEvent(1)))
    assert result.skipped and result.handled == ()
    assert dispatcher.enabled is False


# ---- provider / application -----------------------------------------------------------------------------------------------------------


def test_provider_is_registered_last_and_existing_order_is_unchanged() -> None:
    names = [p.__name__ for p in PROVIDERS]
    assert names[:4] == [
        "CoreServiceProvider", "DatabaseServiceProvider", "AuthenticationServiceProvider", "CacheServiceProvider",
    ]
    assert names[-1] == "EventServiceProvider" and names.count("EventServiceProvider") == 1


def test_dispatcher_is_a_per_application_singleton_built_from_its_settings() -> None:
    app = create_application(make_settings(EVENT_LISTENER_FAILURE_POLICY="fail_fast"))
    container: Container = app.state.container
    dispatcher = container.resolve(EventDispatcher)
    assert dispatcher is container.resolve(EventDispatcher)
    with container.create_scope() as scope:
        assert container.resolve(EventDispatcher, scope=scope) is dispatcher
    assert dispatcher.failure_policy == "fail_fast" and dispatcher.enabled


def test_explicit_listeners_from_the_provider_mapping(monkeypatch: pytest.MonkeyPatch) -> None:
    class Custom(EventServiceProvider):
        LISTENERS = ((PlainEvent, SyncListener), ("plain.*", AsyncListener))

    app = create_application(make_settings(), provider_classes=(*PROVIDERS[:-1], Custom))
    dispatcher = app.state.container.resolve(EventDispatcher)
    assert [i.kind for i in dispatcher.registered()] == ["class", "pattern"]


def test_applications_have_isolated_registries() -> None:
    a = create_application(make_settings())
    b = create_application(make_settings())
    da, db = a.state.container.resolve(EventDispatcher), b.state.container.resolve(EventDispatcher)
    assert da is not db
    seen: list[str] = []
    da.listen(PlainEvent, lambda e: seen.append("a"))
    run(db.dispatch(PlainEvent(1)))
    assert seen == [] and db.registered() == ()
    run(da.dispatch(PlainEvent(1)))
    assert seen == ["a"]


def test_shutdown_closes_only_that_applications_dispatcher() -> None:
    a = create_application(make_settings())
    b = create_application(make_settings())
    da, db = a.state.container.resolve(EventDispatcher), b.state.container.resolve(EventDispatcher)
    da.listen(PlainEvent, lambda e: None)
    db.listen(PlainEvent, lambda e: None)
    with TestClient(a):
        pass
    assert da.closed and da.registered() == ()
    assert not db.closed and len(db.registered()) == 1
    with pytest.raises(EventDispatcherClosedError):
        run(da.dispatch(PlainEvent(1)))
    with pytest.raises(EventDispatcherClosedError):
        da.listen(PlainEvent, lambda e: None)
    da.close()  # idempotent


def test_dispatcher_can_be_overridden_in_tests() -> None:
    app = create_application(make_settings())
    fake, _, _ = make_dispatcher()
    app.state.container.override(EventDispatcher, instance=fake)
    assert app.state.container.resolve(EventDispatcher) is fake


def test_event_modules_hold_no_module_level_mutable_state() -> None:
    import fastapi_modular_framework.events.base as base
    import fastapi_modular_framework.events.contracts as contracts
    import fastapi_modular_framework.events.discovery as discovery
    import fastapi_modular_framework.events.dispatcher as dispatcher_module
    import fastapi_modular_framework.events.naming as naming
    import fastapi_modular_framework.events.registry as registry
    import fastapi_modular_framework.providers.events as provider

    for module in (base, contracts, discovery, dispatcher_module, naming, registry, provider):
        mutable = [
            n for n, v in vars(module).items()
            if isinstance(v, (dict, list, set)) and not n.startswith("__")
        ]
        assert mutable == [], (module.__name__, mutable)


def test_events_package_imports_cleanly_without_side_effects() -> None:
    import subprocess

    code = (
        "import sys; import fastapi_modular_framework.events; "
        "assert not any(m.endswith('_listener') for m in sys.modules)"
    )
    proc = subprocess.run([sys.executable, "-c", code], cwd=REAL_ROOT, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr


# ---- discovery ---------------------------------------------------------------------------------------------------------------------------------


@pytest.fixture
def listener_package(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[Any, None, None]:
    """Create throw-away listener packages importable under unique names."""
    created: list[str] = []
    monkeypatch.syspath_prepend(str(tmp_path))

    def make(files: dict[str, str]) -> str:
        name = f"ev_pkg_{uuid.uuid4().hex[:8]}"
        pkg = tmp_path / name
        pkg.mkdir()
        (pkg / "__init__.py").write_text("")
        for filename, source in files.items():
            (pkg / filename).write_text(textwrap.dedent(source))
        importlib.invalidate_caches()
        created.append(name)
        return name

    yield make
    for module in [m for m in sys.modules if m.split(".")[0] in created]:
        del sys.modules[module]


GOOD = """
    from tests.test_events import UserRegistered

    class WelcomeListener:
        listen_to = UserRegistered
        priority = 5
        def handle(self, event): ...

    class AuditListener:
        listen_to = ("user.*", "billing.payment_failed")
        def handle(self, event): ...

    class ManualOnlyListener:
        listen_to = None
        def handle(self, event): ...
"""


def test_discovery_registers_listeners_deterministically(listener_package: Any) -> None:
    pkg = listener_package({"b_listener.py": GOOD.replace("Welcome", "BWelcome").replace("Audit", "BAudit").replace("ManualOnly", "BManual"), "a_listener.py": GOOD})
    dispatcher, _, _ = make_dispatcher()
    report = discover_listeners(dispatcher, pkg)
    assert (report.modules_scanned, report.modules_imported, report.skipped_duplicates) == (2, 2, 0)
    assert [r.split(" -> ")[0].rsplit(".", 1)[1] for r in report.registered] == [
        "AuditListener", "AuditListener", "WelcomeListener",
        "BAuditListener", "BAuditListener", "BWelcomeListener",
    ]  # files sorted, classes sorted, tuple order kept
    infos = dispatcher.listeners_for(UserRegistered(1, "x"))
    assert [i.priority for i in infos] == [5, 5, 0, 0]  # priority honoured; manual-only not registered
    assert len(dispatcher.registered()) == 6
    again = make_dispatcher()[0]
    discover_listeners(again, pkg)
    assert [i.listener for i in again.registered()] == [i.listener for i in dispatcher.registered()]


def test_discovered_listeners_actually_run(listener_package: Any) -> None:
    pkg = listener_package({
        "x_listener.py": """
            class XListener:
                listen_to = "plain.event"
                calls = []
                def handle(self, event):
                    XListener.calls.append(event.value)
        """,
    })
    dispatcher, _, _ = make_dispatcher()
    discover_listeners(dispatcher, pkg)
    run(dispatcher.dispatch(PlainEvent(3)))
    assert sys.modules[f"{pkg}.x_listener"].XListener.calls == [3]


def test_discovery_twice_is_idempotent(listener_package: Any) -> None:
    pkg = listener_package({"a_listener.py": GOOD})
    dispatcher, _, _ = make_dispatcher()
    first = discover_listeners(dispatcher, pkg)
    second = discover_listeners(dispatcher, pkg)
    assert len(first.registered) == 3 and second.registered == () and second.skipped_duplicates == 3
    assert len(dispatcher.registered()) == 3


def test_discovery_skips_explicitly_registered_listeners(listener_package: Any) -> None:
    pkg = listener_package({"a_listener.py": GOOD})
    dispatcher, _, _ = make_dispatcher()
    module = importlib.import_module(f"{pkg}.a_listener")
    dispatcher.listen(UserRegistered, module.WelcomeListener, priority=5)
    report = discover_listeners(dispatcher, pkg)
    assert report.skipped_duplicates == 1 and len(dispatcher.registered()) == 3


def test_discovery_never_imports_unrelated_modules(listener_package: Any) -> None:
    pkg = listener_package({
        "helper.py": "raise RuntimeError('must not be imported')",  # wrong file name
        "util_listener.py": "raise RuntimeError('must not be imported')",  # no listen_to class
        "plain_listener.py": "class Helper:\n    pass\n",
        "ok_listener.py": GOOD,
    })
    dispatcher, _, _ = make_dispatcher()
    report = discover_listeners(dispatcher, pkg)
    assert report.modules_scanned == 3 and report.modules_imported == 1
    assert f"{pkg}.helper" not in sys.modules and f"{pkg}.util_listener" not in sys.modules
    assert f"{pkg}.plain_listener" not in sys.modules


def test_discovery_ignores_classes_imported_from_other_modules(listener_package: Any) -> None:
    pkg = listener_package({
        "a_listener.py": "class BaseListener:\n    listen_to = 'x.y'\n    def handle(self, e): ...\n",
        "b_listener.py": "from .a_listener import BaseListener\n\nclass Sub(BaseListener):\n    listen_to = 'x.z'\n    def handle(self, e): ...\n",
    })
    dispatcher, _, _ = make_dispatcher()
    report = discover_listeners(dispatcher, pkg)
    assert len(report.registered) == 2  # BaseListener once (from a), Sub once (from b)


def test_discovery_ignores_symlinks(listener_package: Any, tmp_path: Path) -> None:
    pkg = listener_package({})
    outside = tmp_path / "outside_listener.py"
    outside.write_text(GOOD)
    (tmp_path / pkg / "linked_listener.py").symlink_to(outside)
    report = discover_listeners(make_dispatcher()[0], pkg)
    assert report.modules_scanned == 0


@pytest.mark.parametrize(
    ("source", "reason"),
    [
        ("class L:\n    listen_to = 'user.registered'\n", "no handle"),
        ("class L:\n    listen_to = 'Bad Name'\n    def handle(self, e): ...\n", "bad name"),
        ("class L:\n    listen_to = 5\n    def handle(self, e): ...\n", "bad type"),
        ("class L:\n    listen_to = ()\n    def handle(self, e): ...\n", "empty"),
        ("class L:\n    listen_to = 'a.b'\n    priority = 'high'\n    def handle(self, e): ...\n", "bad priority"),
        ("class L:\n    listen_to = 'a.b'\n    def handle(self, e): ...\nraise RuntimeError('import time failure')\n", "import error"),
        ("class L:\n    listen_to = 'a.b'\n    def handle(self, e:\n", "syntax"),
    ],
)
def test_invalid_listeners_fail_discovery_loudly(listener_package: Any, source: str, reason: str) -> None:
    pkg = listener_package({"bad_listener.py": source})
    with pytest.raises(ListenerDiscoveryError):
        discover_listeners(make_dispatcher()[0], pkg)


def test_missing_listener_package_is_an_error() -> None:
    with pytest.raises(ListenerDiscoveryError):
        discover_listeners(make_dispatcher()[0], "no_such_package_xyz.listeners")


def test_discovery_error_messages_do_not_echo_source_text(listener_package: Any) -> None:
    pkg = listener_package({"bad_listener.py": "class L:\n    listen_to = 'a.b'\nSECRET = 'hunter2'\nraise RuntimeError('hunter2')\n"})
    with pytest.raises(ListenerDiscoveryError) as info:
        discover_listeners(make_dispatcher()[0], pkg)
    assert "hunter2" not in info.value.message


def test_real_listeners_package_is_empty_by_default() -> None:
    report = discover_listeners(make_dispatcher()[0])
    assert report.registered == ()


def test_provider_runs_discovery_only_when_enabled(monkeypatch: pytest.MonkeyPatch, listener_package: Any) -> None:
    pkg = listener_package({"a_listener.py": GOOD})
    monkeypatch.setattr(
        "fastapi_modular_framework.providers.events.discover_listeners",
        lambda dispatcher: discover_listeners(dispatcher, pkg),
    )
    off = create_application(make_settings(EVENT_AUTO_DISCOVERY=False))
    assert off.state.container.resolve(EventDispatcher).registered() == ()
    on = create_application(make_settings(EVENT_AUTO_DISCOVERY=True))
    assert len(on.state.container.resolve(EventDispatcher).registered()) == 3
    disabled = create_application(make_settings(EVENTS_ENABLED=False, EVENT_AUTO_DISCOVERY=True))
    assert disabled.state.container.resolve(EventDispatcher).registered() == ()


def test_provider_discovery_failure_fails_application_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(dispatcher: EventDispatcher) -> None:
        raise ListenerDiscoveryError("nope")

    monkeypatch.setattr("fastapi_modular_framework.providers.events.discover_listeners", broken)
    with pytest.raises(ListenerDiscoveryError):
        create_application(make_settings(EVENT_AUTO_DISCOVERY=True))


# ---- CLI ------------------------------------------------------------------------------------------------------------------------------------------


def invoke(*args: str) -> Any:
    return runner.invoke(create_cli(), list(args))


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "proj"
    root.mkdir()
    (root / "manage.py").write_text("")
    (root / "app").mkdir()
    monkeypatch.chdir(root)
    return root


def load(path: Path, name: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_new_commands_are_registered() -> None:
    out = invoke("--help").output
    for name in ("make:event", "make:listener", "event:list"):
        assert name in out
    assert invoke("make:event", "--help").exit_code == 0


def test_make_event_generates_a_working_event(project: Path) -> None:
    result = invoke("make:event", "UserRegistered")
    assert result.exit_code == 0, result.output
    path = project / "app/events/user_registered.py"
    assert "app/events/user_registered.py" in result.output and "'user.registered'" in result.output
    ast.parse(path.read_text())
    assert not (project / "app/events/__init__.py").exists()  # nothing else touched
    # make it runnable: add real fields, then load it
    path.write_text(path.read_text().replace("    # TODO", "    user_id: int = 0\n    # TODO"))
    module = load(path, "gen_event")
    event = module.UserRegistered(user_id=3)
    assert event.event_name == "user.registered" and event.user_id == 3
    with pytest.raises(FrozenInstanceError):
        event.user_id = 4


@pytest.fixture
def project_events_importable(project: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[Path, None, None]:
    """Let ``app.events.<generated>`` (the user's own package in the temp project) be importable."""
    monkeypatch.syspath_prepend(str(project))
    yield project
    for name in [m for m in sys.modules if m == "app" or m.startswith("app.")]:
        sys.modules.pop(name, None)


def test_make_listener_generates_a_working_listener(project_events_importable: Path) -> None:
    project = project_events_importable
    assert invoke("make:event", "UserRegistered").exit_code == 0
    result = invoke("make:listener", "SendWelcomeEmail", "--event", "UserRegistered")
    assert result.exit_code == 0, result.output
    path = project / "app/events/listeners/send_welcome_email_listener.py"
    assert "send_welcome_email_listener.py" in result.output
    source = path.read_text()
    assert "class SendWelcomeEmailListener" in source and "listen_to = UserRegistered" in source
    assert "async def handle(self, event: UserRegistered)" in source
    assert (project / "app/events/listeners/__init__.py").is_file()  # package created
    assert "does not exist yet" not in result.output  # the event file exists
    assert "Not registered" in result.output

    module = load(path, "gen_listener")  # compiles and imports against the real framework
    from app.events.user_registered import UserRegistered as GeneratedEvent

    assert module.SendWelcomeEmailListener.listen_to is GeneratedEvent
    dispatcher, _, _ = make_dispatcher()
    dispatcher.listen(module.SendWelcomeEmailListener.listen_to, module.SendWelcomeEmailListener)
    assert run(dispatcher.dispatch(GeneratedEvent())).ok  # the stub handler runs


def test_make_listener_without_event_is_inert_but_valid(project: Path) -> None:
    from fastapi_modular_framework.events.discovery import _declares_listen_to

    result = invoke("make:listener", "Plain")
    assert result.exit_code == 0, result.output
    path = project / "app/events/listeners/plain_listener.py"
    module = load(path, "gen_plain_listener")
    assert not hasattr(module.PlainListener, "listen_to")  # explicit-registration only
    assert _declares_listen_to(path.read_text(), path.name) is False  # discovery ignores it
    dispatcher, _, _ = make_dispatcher()
    dispatcher.listen(PlainEvent, module.PlainListener)
    assert run(dispatcher.dispatch(PlainEvent(1))).ok


def test_make_listener_notes_when_the_event_is_missing(project: Path) -> None:
    result = invoke("make:listener", "SendWelcomeEmail", "--event", "UserRegistered")
    assert result.exit_code == 0
    assert "app/events/user_registered.py does not exist yet" in result.output


def test_generators_refuse_to_overwrite_without_force(project: Path) -> None:
    invoke("make:event", "UserRegistered")
    invoke("make:listener", "Notify")
    for args in (("make:event", "UserRegistered"), ("make:listener", "Notify")):
        result = invoke(*args)
        assert result.exit_code == 1 and "--force" in result.output
    (project / "app/events/user_registered.py").write_text("# mine\n")
    (project / "app/events/listeners/notify_listener.py").write_text("# mine\n")
    assert invoke("make:event", "UserRegistered").exit_code == 1
    assert (project / "app/events/user_registered.py").read_text() == "# mine\n"
    assert invoke("make:event", "UserRegistered", "--force").exit_code == 0
    assert invoke("make:listener", "Notify", "-f").exit_code == 0
    assert "mine" not in (project / "app/events/user_registered.py").read_text()
    assert "mine" not in (project / "app/events/listeners/notify_listener.py").read_text()


@pytest.mark.parametrize("bad", ["../evil", "a/b", "a\\b", "..", ".hidden", "a.b", "1abc", "class", "", "x y!"])
def test_generators_block_invalid_names_and_traversal(project: Path, bad: str) -> None:
    for command in ("make:event", "make:listener"):
        result = invoke(command, bad)
        assert result.exit_code == 2, (command, bad, result.output)
    assert not (project / "app/events").exists()
    assert not (project.parent / "evil.py").exists()


def test_invalid_event_option_is_rejected(project: Path) -> None:
    for bad in ("../x", "a/b", "class"):
        assert invoke("make:listener", "Notify", "--event", bad).exit_code == 2
    assert not (project / "app/events").exists()


@pytest.mark.parametrize("reserved", ["Dispatcher", "Registry", "Base", "Contracts", "Discovery", "Exceptions", "Naming", "Listeners"])
def test_event_names_cannot_overwrite_framework_modules(project: Path, reserved: str) -> None:
    result = invoke("make:event", reserved, "--force")
    assert result.exit_code == 2 and "collide" in result.output
    assert not (project / "app/events").exists()


def test_generators_block_symlink_escape(project: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (project / "app/events").symlink_to(outside, target_is_directory=True)
    assert invoke("make:event", "UserRegistered").exit_code == 2
    assert list(outside.iterdir()) == []


def test_generators_do_not_touch_unrelated_files(project: Path) -> None:
    (project / "app/providers").mkdir()
    provider = project / "app/providers/events.py"
    provider.write_text("# untouched\n")
    invoke("make:event", "UserRegistered")
    invoke("make:listener", "Notify", "--event", "UserRegistered")
    assert provider.read_text() == "# untouched\n"
    created = {p.relative_to(project).as_posix() for p in project.rglob("*.py")}
    assert created == {
        "manage.py",
        "app/providers/events.py",
        "app/events/user_registered.py",
        "app/events/listeners/__init__.py",
        "app/events/listeners/notify_listener.py",
    }


def test_event_list_command_reports_the_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    class Custom(EventServiceProvider):
        LISTENERS = ((UserRegistered, SyncListener), ("user.*", AsyncListener))

    from fastapi_modular_framework.core import application

    original = application.create_application
    monkeypatch.setattr(
        "fastapi_modular_framework.cli.commands.event_list.create_application",
        lambda settings: original(settings, provider_classes=(*PROVIDERS[:-1], Custom)),
    )
    result = invoke("event:list")
    assert result.exit_code == 0, result.output
    assert "Failure policy: continue" in result.output and "Auto-discovery: off" in result.output
    assert "[class] " in result.output and "SyncListener" in result.output
    assert "[pattern] user.* -> " in result.output
    assert "Application booted" not in result.output


def test_event_list_with_no_listeners() -> None:
    result = invoke("event:list")
    assert result.exit_code == 0 and "No listeners registered." in result.output
