"""Tests for the notifications module (core, channels, drivers, templates, queue, CLI, provider).

No real SMTP, SMS or Firebase service is used: drivers are fakes, ``smtplib`` is mocked and
``firebase_admin`` is a stub module. Databases are SQLite files in tmp_path.
"""

import asyncio
from datetime import timezone
import logging
import os
from pathlib import Path
import shutil
import smtplib
import subprocess
import sys
import types
from typing import Any

from fastapi import FastAPI
import pytest
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker

from fastapi_modular_framework.core.application import create_application
from fastapi_modular_framework.core.config import Settings
from fastapi_modular_framework.database.base import Base
from fastapi_modular_framework.framework.container import Container
from fastapi_modular_framework.notifications.base import Notification
from fastapi_modular_framework.notifications.channels.database import DatabaseChannel
from fastapi_modular_framework.notifications.channels.mail import MailChannel
from fastapi_modular_framework.notifications.channels.push import PushChannel
from fastapi_modular_framework.notifications.channels.sms import SmsChannel
from fastapi_modular_framework.notifications.contracts import Channel, MailDriver, PushDelivery, PushDriver, SmsDriver
from fastapi_modular_framework.notifications.dispatcher import NotificationDispatcher
from fastapi_modular_framework.notifications.drivers.smtp import SmtpMailDriver
from fastapi_modular_framework.notifications.exceptions import (
    AttachmentError,
    ChannelDeliveryError,
    DuplicateChannelError,
    DuplicateNotificationError,
    InvalidNotificationError,
    InvalidRecipientError,
    NotificationConfigurationError,
    NotificationDependencyError,
    NotificationDeliveryError,
    NotificationPayloadError,
    TemplateError,
    UnknownChannelError,
    UnknownNotificationError,
)
from fastapi_modular_framework.notifications.jobs import QueueNotificationGateway, SendNotificationJob, register_job
from fastapi_modular_framework.notifications.manager import NotificationManager
from fastapi_modular_framework.notifications.messages import (
    Attachment,
    MailMessage,
    PushMessage,
    SmsMessage,
    normalize_device_tokens,
    validate_email_address,
    validate_phone_number,
)
from fastapi_modular_framework.notifications.recipients import AnonymousNotifiable, recipient_of
from fastapi_modular_framework.notifications.registry import ChannelRegistry, NotificationRegistry
from fastapi_modular_framework.notifications.repositories.notification_repository import NotificationRepository
from fastapi_modular_framework.notifications.services.notification_service import NotificationService
from fastapi_modular_framework.notifications.templates import TemplateRenderer
from fastapi_modular_framework.providers import PROVIDERS
from fastapi_modular_framework.providers.notifications import NotificationServiceProvider
from fastapi_modular_framework.queue.drivers.database import DatabaseQueueDriver
from fastapi_modular_framework.queue.manager import QueueManager
from fastapi_modular_framework.queue.registry import JobRegistry
from fastapi_modular_framework.queue.retry import RetryPolicy
from fastapi_modular_framework.queue.worker import Worker
from tests.helpers import make_app_project, make_settings

ROOT = Path(__file__).resolve().parent.parent


def run(coro: Any) -> Any:
    return asyncio.run(coro)


# ---- fixtures & fakes -----------------------------------------------------------------------


class FakeUser:
    def __init__(self, id: int = 1, email: str | None = "ann@example.com", phone: str | None = "+14155550101", tokens: Any = ("device-token-1",)) -> None:
        self.id = id
        self.email = email
        self.phone_number = phone
        self.device_tokens = list(tokens) if tokens else []


class FakeMail(MailDriver):
    def __init__(self, fail: bool = False) -> None:
        self.sent: list[tuple[str, MailMessage]] = []
        self.fail = fail
        self.closed = False

    async def send(self, to: str, message: MailMessage) -> None:
        if self.fail:
            raise ChannelDeliveryError("The mail server refused the message.")
        self.sent.append((to, message))

    def close(self) -> None:
        self.closed = True


class FakeSms(SmsDriver):
    def __init__(self) -> None:
        self.sent: list[SmsMessage] = []

    async def send(self, message: SmsMessage) -> dict[str, Any]:
        self.sent.append(message)
        return {"id": "sms-1", "secret": "not-exposed"}


class FakePush(PushDriver):
    def __init__(self, success: int = 1) -> None:
        self.calls: list[tuple[list[str], PushMessage]] = []
        self.success = success

    async def send(self, tokens: list[str], message: PushMessage) -> PushDelivery:
        self.calls.append((tokens, message))
        return PushDelivery(success=self.success, failure=len(tokens) - self.success, invalid_tokens=[])


class Welcome(Notification):
    def __init__(self, greeting: str = "hi") -> None:
        self.greeting = greeting

    def via(self, notifiable: Any) -> list[str]:
        return ["database", "mail"]

    def to_database(self, notifiable: Any) -> dict[str, Any]:
        return {"greeting": self.greeting}

    def to_mail(self, notifiable: Any) -> dict[str, Any]:
        return {"subject": "Welcome", "body": f"{self.greeting}!"}


class AllChannels(Notification):
    def via(self, notifiable: Any) -> list[str]:
        return ["database", "mail", "sms", "push"]

    def to_database(self, n: Any) -> dict[str, Any]:
        return {"k": 1}

    def to_mail(self, n: Any) -> dict[str, Any]:
        return {"subject": "s", "body": "b"}

    def to_sms(self, n: Any) -> str:
        return "hello"

    def to_push(self, n: Any) -> dict[str, Any]:
        return {"title": "t", "body": "b", "data": {"a": "b"}}


@pytest.fixture
def engine(tmp_path: Path):  # type: ignore[no-untyped-def]
    import fastapi_modular_framework.notifications.models  # noqa: F401
    import fastapi_modular_framework.queue.models  # noqa: F401

    eng = create_engine(f"sqlite:///{tmp_path / 'n.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng, tables=[Base.metadata.tables[t] for t in ("notifications", "queued_jobs", "failed_jobs")])
    yield eng
    eng.dispose()


@pytest.fixture
def factory(engine):  # type: ignore[no-untyped-def]
    return sessionmaker(engine, expire_on_commit=False)


def build_manager(factory: Any, mail: MailDriver | None = None, sms: SmsDriver | None = None, push: PushDriver | None = None, **kw: Any) -> NotificationManager:
    channels = ChannelRegistry()
    channels.register(DatabaseChannel(factory))
    if mail is not None:
        channels.register(MailChannel(mail))
    if sms is not None:
        channels.register(SmsChannel(sms))
    if push is not None:
        channels.register(PushChannel(push))
    dispatcher = NotificationDispatcher(channels, timeout=kw.pop("timeout", 5), default_channel="database")
    return NotificationManager(NotificationRegistry(), channels, dispatcher, **kw)


@pytest.fixture
def mail() -> FakeMail:
    return FakeMail()


@pytest.fixture
def manager(factory, mail):  # type: ignore[no-untyped-def]
    mgr = build_manager(factory, mail, FakeSms(), FakePush())
    mgr.register(Welcome, AllChannels)
    return mgr


def rows(factory: Any) -> list[Any]:
    from fastapi_modular_framework.notifications.models.notification import NotificationRecord

    with factory() as s:
        return list(s.query(NotificationRecord).all())


# ---- 1. core ---------------------------------------------------------------------------------


def test_send_to_database_and_mail(manager, factory, mail) -> None:  # type: ignore[no-untyped-def]
    result = run(manager.send(FakeUser(), Welcome("hello")))
    assert result.ok and [c.status for c in result.channels] == ["sent", "sent"]
    assert mail.sent[0][0] == "ann@example.com" and mail.sent[0][1].body == "hello!"
    assert len(rows(factory)) == 1 and result.notifiable == "fake_user:1"


def test_send_many_isolates_recipients(manager, mail) -> None:  # type: ignore[no-untyped-def]
    users = [FakeUser(1), FakeUser(2, email=None), FakeUser(3)]
    with pytest.raises(NotificationDeliveryError) as exc:
        run(manager.send_many(users, Welcome()))
    results = exc.value.results
    assert [r.ok for r in results] == [True, False, True]
    assert len(mail.sent) == 2  # the others still got their mail
    assert [r.ok for r in run(manager.send_many(users, Welcome(), raise_on_failure=False))] == [True, False, True]


def test_failure_is_not_swallowed_but_other_channels_run(factory) -> None:  # type: ignore[no-untyped-def]
    mgr = build_manager(factory, FakeMail(fail=True))
    mgr.register(Welcome)
    with pytest.raises(NotificationDeliveryError) as exc:
        run(mgr.send(FakeUser(), Welcome()))
    result = exc.value.result
    assert result.channel("database").status == "sent" and result.channel("mail").failed
    assert [c.channel for c in result.failed_channels] == ["mail"]
    assert "refused" in result.channel("mail").error
    soft = run(mgr.send(FakeUser(), Welcome(), raise_on_failure=False))
    assert not soft.ok


def test_default_channel_and_unknown_channel(factory) -> None:  # type: ignore[no-untyped-def]
    class Plain(Notification):
        def to_database(self, n: Any) -> dict[str, Any]:
            return {"a": 1}

    class Odd(Notification):
        def via(self, n: Any) -> list[str]:
            return ["pigeon"]

    mgr = build_manager(factory)
    assert run(mgr.send(FakeUser(), Plain())).channels[0].channel == "database"
    with pytest.raises(NotificationDeliveryError) as exc:
        run(mgr.send(FakeUser(), Odd()))
    assert exc.value.result.channels[0].error_class == "UnknownChannelError"


def test_missing_to_method_and_bad_types(factory) -> None:  # type: ignore[no-untyped-def]
    class NoMail(Notification):
        def via(self, n: Any) -> list[str]:
            return ["mail"]

    mgr = build_manager(factory, FakeMail())
    with pytest.raises(NotificationDeliveryError) as exc:
        run(mgr.send(FakeUser(), NoMail()))
    assert exc.value.result.channels[0].error_class == "InvalidNotificationError"
    with pytest.raises(InvalidNotificationError):
        run(mgr.send(FakeUser(), object()))  # type: ignore[arg-type]


def test_delivery_timeout_is_a_failed_channel(factory) -> None:  # type: ignore[no-untyped-def]
    class Slow(MailDriver):
        async def send(self, to: str, message: MailMessage) -> None:
            await asyncio.sleep(5)

    mgr = build_manager(factory, Slow(), timeout=0.1)
    mgr.register(Welcome)
    result = run(mgr.send(FakeUser(), Welcome(), raise_on_failure=False))
    assert result.channel("mail").failed and "time" in result.channel("mail").error.lower()
    assert result.channel("database").status == "sent"


def test_unexpected_exception_is_generic_and_logged_safely(factory) -> None:  # type: ignore[no-untyped-def]
    class Leaky(MailDriver):
        async def send(self, to: str, message: MailMessage) -> None:
            raise RuntimeError("password=hunter2 host=10.0.0.1")

    mgr = build_manager(factory, Leaky())
    mgr.register(Welcome)
    result = run(mgr.send(FakeUser(), Welcome(), raise_on_failure=False))
    failed = result.channel("mail")
    assert failed.error_class == "RuntimeError" and "hunter2" not in repr(result) and "10.0.0.1" not in repr(result)


# ---- 2. registries ---------------------------------------------------------------------------


def test_notification_registry() -> None:
    registry = NotificationRegistry()
    registry.register(Welcome)
    registry.register(Welcome)  # same class again is a no-op
    assert registry.names() == ("Welcome",) and registry.get("Welcome") is Welcome and registry.is_registered(Welcome())

    class Welcome2(Notification):
        notification_name = "Welcome"

    with pytest.raises(DuplicateNotificationError):
        registry.register(Welcome2)
    with pytest.raises(UnknownNotificationError):
        registry.get("Nope")
    with pytest.raises(UnknownNotificationError):
        registry.name_for(AllChannels())


def test_channel_registry(factory) -> None:  # type: ignore[no-untyped-def]
    channels = ChannelRegistry()
    channels.register(DatabaseChannel(factory))
    with pytest.raises(DuplicateChannelError):
        channels.register(DatabaseChannel(factory))
    with pytest.raises(UnknownChannelError):
        channels.get("mail")

    class Bad(Channel):
        name = "Bad Name!"

        async def send(self, *a: Any, **k: Any) -> dict[str, Any]:
            return {}

    with pytest.raises(InvalidNotificationError):
        channels.register(Bad())


def test_custom_channel(factory) -> None:  # type: ignore[no-untyped-def]
    seen: list[str] = []

    class Slack(Channel):
        name = "slack"

        async def send(self, notification: Any, notifiable: Any, *, notification_id: str) -> dict[str, Any]:
            seen.append(notification.message_for("slack", notifiable))
            return {}

    class Ping(Notification):
        def via(self, n: Any) -> list[str]:
            return ["slack"]

        def to_slack(self, n: Any) -> str:
            return "ping"

    mgr = build_manager(factory)
    mgr.register_channel(Slack())
    run(mgr.send(FakeUser(), Ping()))
    assert seen == ["ping"]


# ---- 3. database channel & service -------------------------------------------------------------


def test_database_service_lifecycle(manager, factory) -> None:  # type: ignore[no-untyped-def]
    ann, bob = FakeUser(1), FakeUser(2)
    for _ in range(3):
        run(manager.send(ann, Welcome("a")))
    run(manager.send(bob, Welcome("b")))
    service = NotificationService(NotificationRepository(factory()))
    page = service.list_for(ann, per_page=2)
    assert page.total == 3 and page.unread == 3 and len(page.items) == 2 and page.pages == 2
    assert page.items[0].created_at.tzinfo is not None and page.items[0].is_read is False
    first = page.items[0]
    assert service.mark_as_read(ann, first.id) and service.mark_as_read(ann, first.id)  # idempotent
    assert service.unread_count(ann) == 2 and service.list_for(ann, unread_only=True).total == 2
    assert service.list_for(ann, type="Welcome").total == 3 and service.list_for(ann, type="Other").total == 0
    assert service.mark_all_as_read(ann) == 2 and service.unread_count(ann) == 0
    # ownership: bob can neither see nor change ann's notifications
    assert service.get(bob, first.id) is None and not service.mark_as_read(bob, first.id) and not service.delete(bob, first.id)
    assert service.delete(ann, first.id) and service.list_for(ann).total == 2 and service.unread_count(bob) == 1
    with pytest.raises(InvalidNotificationError):
        service.list_for(ann, per_page=1000)
    with pytest.raises(InvalidNotificationError):
        service.list_for(ann, page=0)


def test_database_row_has_no_recipient_data_and_is_idempotent(manager, factory) -> None:  # type: ignore[no-untyped-def]
    run(manager.send(FakeUser(), Welcome()))
    record = rows(factory)[0]
    assert "ann@example.com" not in record.data and record.notifiable_id == "1" and record.created_at is not None
    repo = NotificationRepository(factory())
    again, created = repo.create(id=record.id, notifiable_type="fake_user", notifiable_id="1", type="Welcome", data="{}")
    assert created is False and len(rows(factory)) == 1


def test_database_payload_validation(factory) -> None:  # type: ignore[no-untyped-def]
    class Big(Notification):
        def to_database(self, n: Any) -> dict[str, Any]:
            return {"blob": "x" * 5000}

    class Secret(Notification):
        def to_database(self, n: Any) -> dict[str, Any]:
            return {"password": "p"}

    class Weird(Notification):
        def to_database(self, n: Any) -> dict[str, Any]:
            return {"obj": object()}

    mgr = build_manager(factory)
    mgr.channels.register  # noqa: B018
    mgr.channels._channels["database"] = DatabaseChannel(factory, max_payload_size=1024)  # type: ignore[attr-defined]
    for cls in (Big, Secret, Weird):
        result = run(mgr.send(FakeUser(), cls(), raise_on_failure=False))
        assert result.channels[0].error_class == "NotificationPayloadError", cls
    assert rows(factory) == []


def test_database_rejects_anonymous(factory) -> None:  # type: ignore[no-untyped-def]
    mgr = build_manager(factory)
    result = run(mgr.send(AnonymousNotifiable({"mail": "a@example.com"}), Welcome(), raise_on_failure=False))
    assert result.channel("database").error_class == "InvalidRecipientError"


# ---- 4. mail channel ---------------------------------------------------------------------------


def test_mail_validation_cc_bcc_and_headers() -> None:
    assert validate_email_address("a@example.com") == "a@example.com"
    for bad in ("nope", "a@b.c\r\nBcc: x@y.z", "", None, "a@@example.com"):
        with pytest.raises((InvalidRecipientError, ValueError)):
            validate_email_address(bad)
    msg = MailMessage.from_value({"subject": "S", "body": "b", "cc": ["c@example.com"], "bcc": ["d@example.com"], "reply_to": "r@example.com"}).validated()
    assert msg.cc == ["c@example.com"] or tuple(msg.cc) == ("c@example.com",)
    with pytest.raises(InvalidNotificationError):
        MailMessage.from_value({"subject": "Line\nBreak", "body": "b"}).validated()
    with pytest.raises(InvalidNotificationError):
        MailMessage.from_value({"subject": "s"}).validated()  # no body at all


def test_mail_channel_attachments_limit(factory) -> None:  # type: ignore[no-untyped-def]
    class WithFile(Notification):
        def __init__(self, size: int = 10) -> None:
            self.size = size

        def via(self, n: Any) -> list[str]:
            return ["mail"]

        def to_mail(self, n: Any) -> dict[str, Any]:
            return {"subject": "s", "body": "b", "attachments": [Attachment("report.txt", b"x" * self.size, "text/plain")]}

    driver = FakeMail()
    channel = MailChannel(driver, max_attachment_size=100)
    assert run(channel.send(WithFile(10), FakeUser(), notification_id="1"))["attachments"] == 1
    with pytest.raises(AttachmentError):
        run(channel.send(WithFile(101), FakeUser(), notification_id="2"))
    for bad in ("../../etc/passwd", "a/b.txt", ""):
        with pytest.raises((AttachmentError, ValueError)):
            Attachment(bad, b"x")
    with pytest.raises((AttachmentError, ValueError)):
        Attachment("a.txt", "not bytes")  # type: ignore[arg-type]


def test_mail_requires_recipient_address() -> None:
    class N(Notification):
        def to_mail(self, n: Any) -> dict[str, Any]:
            return {"subject": "s", "body": "b"}

    with pytest.raises(InvalidRecipientError):
        run(MailChannel(FakeMail()).send(N(), FakeUser(email=None), notification_id="1"))
    anon = AnonymousNotifiable({"mail": "x@example.com"})
    driver = FakeMail()
    run(MailChannel(driver).send(N(), anon, notification_id="1"))
    assert driver.sent[0][0] == "x@example.com"


# ---- 5. SMTP driver & config -------------------------------------------------------------------


class FakeSMTP:
    instances: list["FakeSMTP"] = []
    raise_on: dict[str, BaseException] = {}

    def __init__(self, host: str, port: int, timeout: float | None = None, context: Any = None) -> None:
        self.host, self.port, self.timeout = host, port, timeout
        self.calls: list[tuple[str, Any]] = []
        self.sent: list[Any] = []
        FakeSMTP.instances.append(self)
        if "connect" in FakeSMTP.raise_on:
            raise FakeSMTP.raise_on["connect"]

    def __enter__(self) -> "FakeSMTP":
        return self

    def __exit__(self, *a: Any) -> None:
        return None

    def starttls(self, context: Any = None) -> None:
        self.calls.append(("starttls", None))

    def login(self, user: str, password: str) -> None:
        if "login" in FakeSMTP.raise_on:
            raise FakeSMTP.raise_on["login"]
        self.calls.append(("login", user))

    def noop(self) -> None:
        self.calls.append(("noop", None))

    def send_message(self, email: Any, from_addr: str, to_addrs: list[str]) -> None:
        if "send" in FakeSMTP.raise_on:
            raise FakeSMTP.raise_on["send"]
        self.sent.append((email, from_addr, to_addrs))


@pytest.fixture(autouse=True)
def reset_fake_smtp() -> None:
    FakeSMTP.instances.clear()
    FakeSMTP.raise_on = {}


def smtp(**kw: Any) -> SmtpMailDriver:
    base: dict[str, Any] = dict(host="smtp.test", port=587, from_address="app@example.com", from_name="App", username="u", password="s3cret-pass",
                                smtp_class=FakeSMTP, smtp_ssl_class=FakeSMTP)
    base.update(kw)
    return SmtpMailDriver(**base)


def test_smtp_builds_html_text_attachment_and_hides_bcc() -> None:
    message = MailMessage.from_value({
        "subject": "Hi", "body": "plain", "html": "<p>html</p>", "cc": ["c@example.com"], "bcc": ["b@example.com"],
        "attachments": [Attachment("a.txt", b"data", "text/plain")],
    }).validated()
    run(smtp().send("to@example.com", message))
    email, from_addr, recipients = FakeSMTP.instances[0].sent[0]
    assert from_addr == "app@example.com" and recipients == ["to@example.com", "c@example.com", "b@example.com"]
    assert email["Bcc"] is None and "b@example.com" not in str(email) and email["Cc"] == "c@example.com"
    kinds = {p.get_content_type() for p in email.walk()}
    assert {"text/plain", "text/html"} <= kinds and email.is_multipart()
    assert [c[0] for c in FakeSMTP.instances[0].calls] == ["starttls", "login"] and FakeSMTP.instances[0].timeout == 10


def test_smtp_errors_are_safe_and_never_leak_server_text() -> None:
    message = MailMessage.from_value({"subject": "s", "body": "b"}).validated()
    cases = {
        "login": smtplib.SMTPAuthenticationError(535, b"bad creds for s3cret-pass"),
        "send": smtplib.SMTPRecipientsRefused({"x@y.z": (550, b"no such user")}),
        "connect": ConnectionRefusedError("10.1.2.3 refused"),
    }
    for where, error in cases.items():
        FakeSMTP.raise_on = {where: error}
        with pytest.raises(ChannelDeliveryError) as exc:
            run(smtp().send("to@example.com", message))
        text = str(exc.value.message)
        assert "s3cret-pass" not in text and "10.1.2.3" not in text and "no such user" not in text
        assert exc.value.__cause__ is None
    FakeSMTP.raise_on = {"connect": TimeoutError()}
    with pytest.raises(ChannelDeliveryError) as exc:
        run(smtp().send("to@example.com", message))
    assert type(exc.value).__name__ == "DeliveryTimeoutError"


def test_smtp_ssl_check_and_repr_hide_password() -> None:
    driver = smtp(use_tls=False, use_ssl=True)
    driver.check()
    assert ("noop", None) in FakeSMTP.instances[0].calls
    assert "s3cret-pass" not in repr(driver) and "s3cret-pass" not in str(vars(driver).get("username"))
    FakeSMTP.raise_on = {"login": smtplib.SMTPAuthenticationError(535, b"x")}
    with pytest.raises(ChannelDeliveryError):
        driver.check()


def test_smtp_settings_validation() -> None:
    ok = make_settings(MAIL_DRIVER="smtp", MAIL_HOST="h", MAIL_FROM_ADDRESS="a@example.com")
    assert ok.MAIL_PORT == 587 and ok.MAIL_USE_TLS is True
    bad: list[dict[str, Any]] = [
        {"MAIL_DRIVER": "smtp"},
        {"MAIL_DRIVER": "smtp", "MAIL_HOST": "h", "MAIL_FROM_ADDRESS": "not-an-email"},
        {"MAIL_DRIVER": "smtp", "MAIL_HOST": "h", "MAIL_FROM_ADDRESS": "a@example.com", "MAIL_USE_TLS": True, "MAIL_USE_SSL": True},
        {"MAIL_DRIVER": "smtp", "MAIL_HOST": "h", "MAIL_FROM_ADDRESS": "a@example.com", "MAIL_USERNAME": "u"},
        {"MAIL_DRIVER": "smtp", "MAIL_HOST": "h", "MAIL_FROM_ADDRESS": "a@example.com", "MAIL_FROM_NAME": "x\ny"},
        {"NOTIFICATION_QUEUE_ENABLED": True},
        {"NOTIFICATION_DEFAULT_CHANNEL": "Bad Name"},
        {"NOTIFICATION_MAX_PAYLOAD_SIZE": 10},
        {"NOTIFICATION_DELIVERY_TIMEOUT": 0},
        {"MAIL_DRIVER": "Smtp Server"},
    ]
    for overrides in bad:
        with pytest.raises(Exception):
            make_settings(**overrides)


# ---- 6. SMS ------------------------------------------------------------------------------------


def test_phone_validation() -> None:
    assert validate_phone_number("+1 (415) 555-0101") == "+14155550101"
    for bad in ("4155550101", "+0123456", "+1", "abc", "+" + "1" * 20, None):
        with pytest.raises((InvalidRecipientError, ValueError)):
            validate_phone_number(bad)


def test_sms_channel() -> None:
    driver = FakeSms()
    channel = SmsChannel(driver, max_length=10)

    class Short(Notification):
        def __init__(self, text: str) -> None:
            self.text = text

        def to_sms(self, n: Any) -> str:
            return self.text

    detail = run(channel.send(Short("hello"), FakeUser(), notification_id="1"))
    assert detail == {"length": 5, "id": "sms-1"} and driver.sent[0].to == "+14155550101"  # provider extras are dropped
    with pytest.raises(InvalidNotificationError):
        run(channel.send(Short("x" * 11), FakeUser(), notification_id="2"))
    with pytest.raises(InvalidRecipientError):
        run(channel.send(Short("hi"), FakeUser(phone=None), notification_id="3"))
    with pytest.raises(InvalidRecipientError):
        run(channel.send(Short("hi"), FakeUser(phone="12345"), notification_id="4"))


def test_custom_sms_driver_registered_through_the_provider(tmp_path: Path) -> None:
    sent: list[SmsMessage] = []

    class Twilio(SmsDriver):
        async def send(self, message: SmsMessage) -> dict[str, Any]:
            sent.append(message)
            return {}

    class P(NotificationServiceProvider):
        SMS_DRIVERS = {"twilio": lambda settings: Twilio()}
        NOTIFICATIONS = (AllChannels,)

    app = app_with(tmp_path, P, SMS_DRIVER="twilio")
    mgr = app.state.container.resolve(NotificationManager)
    assert "sms" in mgr.channels.names()
    run(mgr.channels.get("sms").send(AllChannels(), FakeUser(), notification_id="x"))
    assert sent and sent[0].body == "hello"
    app.state.providers.shutdown_all()


# ---- 7. push -----------------------------------------------------------------------------------


def test_push_channel_multiple_devices() -> None:
    driver = FakePush()
    run(PushChannel(driver).send(AllChannels(), FakeUser(tokens=["token-aaaa", "token-bbbb", "token-aaaa"]), notification_id="1"))
    tokens, message = driver.calls[0]
    assert tokens == ["token-aaaa", "token-bbbb"] and message.title == "t" and message.data == {"a": "b"}
    with pytest.raises(InvalidRecipientError):
        run(PushChannel(driver).send(AllChannels(), FakeUser(tokens=[]), notification_id="2"))
    with pytest.raises(ChannelDeliveryError):
        run(PushChannel(FakePush(success=0)).send(AllChannels(), FakeUser(), notification_id="3"))


def test_push_message_validation() -> None:
    assert PushMessage.from_value({"title": "t", "body": "b", "android": {"priority": "high"}}).android == {"priority": "high"}
    for bad in ({"title": "", "body": "b"}, {"title": "t", "body": "b", "data": {"a": 1}}, {"title": "t", "body": "b", "x": 1}, "text",
                {"title": "t", "body": "b", "data": {f"k{i}": "v" for i in range(51)}}):
        with pytest.raises(InvalidNotificationError):
            PushMessage.from_value(bad)
    assert normalize_device_tokens("token-one") == ["token-one"] and normalize_device_tokens([{"token": "token-xx"}, "token-yy"]) == ["token-xx", "token-yy"]


def stub_firebase(monkeypatch: pytest.MonkeyPatch, *, send_each: Any = None) -> types.SimpleNamespace:
    state = types.SimpleNamespace(initialized=0, deleted=0, batches=[])

    class Msg:
        def __init__(self, **kw: Any) -> None:
            self.kw = kw

    def default_send_each(messages: list[Any], app: Any = None) -> Any:
        state.batches.append(len(messages))
        return types.SimpleNamespace(responses=[types.SimpleNamespace(success=True, exception=None) for _ in messages])

    messaging = types.SimpleNamespace(
        Message=Msg, Notification=lambda **kw: kw, AndroidConfig=lambda **kw: kw, APNSConfig=lambda **kw: kw,
        WebpushConfig=lambda **kw: kw, send_each=send_each or default_send_each,
    )
    credentials = types.SimpleNamespace(Certificate=lambda path: ("cert", path))

    def initialize_app(cred: Any, name: str | None = None) -> Any:
        state.initialized += 1
        return types.SimpleNamespace(name=name)

    root = types.ModuleType("firebase_admin")
    root.initialize_app = initialize_app  # type: ignore[attr-defined]
    root.delete_app = lambda app: setattr(state, "deleted", state.deleted + 1)  # type: ignore[attr-defined]
    root.credentials, root.messaging = credentials, messaging  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "firebase_admin", root)
    monkeypatch.setitem(sys.modules, "firebase_admin.credentials", credentials)  # type: ignore[arg-type]
    monkeypatch.setitem(sys.modules, "firebase_admin.messaging", messaging)  # type: ignore[arg-type]
    return state


def test_fcm_driver_with_stubbed_firebase(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from fastapi_modular_framework.notifications.drivers.fcm import FcmPushDriver

    state = stub_firebase(monkeypatch)
    creds = tmp_path / "fcm.json"
    creds.write_text("{}")
    driver = FcmPushDriver(str(creds))
    message = PushMessage.from_value({"title": "t", "body": "b"})
    delivery = run(driver.send([f"tok{i}" for i in range(600)], message))
    assert delivery.success == 600 and state.batches == [500, 100] and state.initialized == 1
    driver.close()
    assert state.deleted == 1


def test_fcm_requires_configuration_and_dependency(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from fastapi_modular_framework.notifications.drivers.fcm import FcmPushDriver

    creds = tmp_path / "fcm.json"
    creds.write_text("{}")
    monkeypatch.setitem(sys.modules, "firebase_admin", None)  # simulates "not installed"
    with pytest.raises(NotificationDependencyError):
        run(FcmPushDriver(str(creds)).send(["token-aaaa"], PushMessage.from_value({"title": "t", "body": "b"})))
    stub_firebase(monkeypatch)
    with pytest.raises(NotificationConfigurationError):  # no fake delivery when credentials are missing
        FcmPushDriver(str(tmp_path / "missing.json"))
    with pytest.raises(NotificationConfigurationError):
        from fastapi_modular_framework.notifications.drivers import BUILTIN_PUSH, create_driver

        create_driver("push", "fcm", make_settings(PUSH_DRIVER="fcm"), BUILTIN_PUSH, {})


def test_unknown_driver_is_a_clear_error() -> None:
    from fastapi_modular_framework.notifications.drivers import BUILTIN_SMS, create_driver

    with pytest.raises(NotificationConfigurationError) as exc:
        create_driver("sms", "twilio", make_settings(SMS_DRIVER="twilio"), BUILTIN_SMS, {})
    assert "twilio" in exc.value.message


# ---- 8. templates ------------------------------------------------------------------------------


@pytest.fixture
def templates(tmp_path: Path) -> Path:
    d = tmp_path / "tpl"
    d.mkdir()
    (d / "base.html").write_text("<html><body>{% block body %}{% endblock %}</body></html>")
    (d / "welcome.html").write_text("{% extends 'base.html' %}{% block body %}<p>Hi {{ name }}</p>{% endblock %}")
    (d / "welcome.txt").write_text("Hi {{ name }}")
    return d


def test_templates_render_html_and_text_with_autoescape(templates: Path) -> None:
    rendered = TemplateRenderer(templates).render("welcome", {"name": "<b>Ann</b>"})
    assert "&lt;b&gt;Ann&lt;/b&gt;" in rendered.html and rendered.text == "Hi <b>Ann</b>"  # html escaped, text raw


def test_templates_are_safe(templates: Path) -> None:
    renderer = TemplateRenderer(templates)
    with pytest.raises(TemplateError):
        renderer.render("welcome", {})  # missing variable
    for name in ("../secret", "/etc/passwd", "a/b", "nope", ""):
        with pytest.raises(TemplateError):
            renderer.render(name, {"name": "x"})
    (templates / "evil.txt").write_text("{{ ''.__class__.__mro__[1].__subclasses__() }}")
    with pytest.raises(TemplateError):
        renderer.render("evil", {})
    (templates / "inj.txt").write_text("{{ name }}")
    assert renderer.render("inj", {"name": "{{ 7*7 }}"}).text == "{{ 7*7 }}"  # variables are never evaluated
    with pytest.raises(TemplateError):
        renderer.render("welcome", {"name": "x", "api_key": "k"})  # secrets cannot travel through variables
    with pytest.raises(TemplateError):
        renderer.render("welcome", {"name": object()})


def test_template_mail_channel(templates: Path) -> None:
    class N(Notification):
        def to_mail(self, n: Any) -> dict[str, Any]:
            return {"subject": "s", "template": "welcome", "context": {"name": "Ann"}}

    driver = FakeMail()
    run(MailChannel(driver, renderer=TemplateRenderer(templates)).send(N(), FakeUser(), notification_id="1"))
    message = driver.sent[0][1]
    assert "Hi Ann" in message.body and "<p>Hi Ann</p>" in message.html


def test_jinja_missing_is_a_clear_error(monkeypatch: pytest.MonkeyPatch, templates: Path) -> None:
    for name in [m for m in sys.modules if m == "jinja2" or m.startswith("jinja2.")]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.setitem(sys.modules, "jinja2", None)
    with pytest.raises(NotificationDependencyError):
        TemplateRenderer(templates).render("welcome", {"name": "x"})


# ---- 9. queue integration & retry --------------------------------------------------------------


class QueueEnv:
    def __init__(self, factory: Any, engine: Any, mail: FakeMail) -> None:
        self.queue = QueueManager(DatabaseQueueDriver(factory), JobRegistry(), default_queue="default", retry=RetryPolicy(3, 0), default_timeout=30)
        register_job(self.queue)
        register_job(self.queue)  # idempotent
        self.mail = mail
        self.container = Container()
        self.manager = build_manager(factory, mail, gateway=QueueNotificationGateway(self.queue), container=self.container)
        self.manager.register(Welcome)
        self.session_factory = factory
        self.container.instance(NotificationManager, self.manager)
        self.container.instance(sessionmaker, factory)
        self.manager.register_notifiable("fake_user", lambda id, resolve: FakeUser(int(id)) if id != "404" else None)

    def work(self, jobs: int = 4, **kw: Any) -> Any:
        """Run the worker once per expected job (``once`` handles exactly one) and sum the stats."""
        from types import SimpleNamespace

        total = SimpleNamespace(processed=0, succeeded=0, retried=0, failed=0)
        for _ in range(jobs):
            stats = run(Worker(self.queue, self.container, sleep=0.05, once=True, **kw).run())
            for key in vars(total):
                setattr(total, key, getattr(total, key) + getattr(stats, key))
        return total


@pytest.fixture
def qenv(engine, factory, mail) -> QueueEnv:  # type: ignore[no-untyped-def]
    return QueueEnv(factory, engine, mail)


def test_queued_send_delivers_through_worker(qenv, factory) -> None:  # type: ignore[no-untyped-def]
    result = run(qenv.manager.send(FakeUser(7), Welcome("q"), queue=True))
    assert [c.status for c in result.channels] == ["queued", "queued"] and rows(factory) == [] and qenv.mail.sent == []
    stats = qenv.work()
    assert stats.succeeded == 2 and stats.failed == 0
    assert len(rows(factory)) == 1 and rows(factory)[0].id == result.notification_id
    assert qenv.mail.sent[0][1].body == "q!" and qenv.mail.sent[0][0] == "ann@example.com"


def test_queued_payload_contains_no_recipient_address(qenv, engine) -> None:  # type: ignore[no-untyped-def]
    run(qenv.manager.send(FakeUser(7), Welcome("q"), queue=True))
    with engine.connect() as conn:
        stored = " ".join(str(v) for r in conn.exec_driver_sql("select * from queued_jobs").fetchall() for v in r)
    assert "ann@example.com" not in stored and "Welcome" in stored and "fake_user" in stored


def test_queued_failure_is_retried_then_succeeds(qenv, factory) -> None:  # type: ignore[no-untyped-def]
    qenv.mail.fail = True
    run(qenv.manager.send(FakeUser(), Welcome(), queue=True))
    stats = qenv.work(jobs=2)
    assert stats.retried == 1 and stats.succeeded == 1 and len(rows(factory)) == 1  # database delivered, mail will be retried
    qenv.mail.fail = False
    stats = qenv.work(jobs=1)
    assert stats.succeeded == 1 and len(qenv.mail.sent) == 1
    assert len(rows(factory)) == 1  # at-least-once, but the database channel never duplicates


def test_queued_failure_exhausts_into_failed_jobs(qenv) -> None:  # type: ignore[no-untyped-def]
    qenv.mail.fail = True
    run(qenv.manager.send(FakeUser(), Welcome(), queue=True))
    stats = qenv.work(jobs=5)
    assert stats.failed == 1 and qenv.queue.failed.count() == 1


def test_queue_rejections(qenv, factory) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(InvalidRecipientError):
        run(qenv.manager.send(AnonymousNotifiable({"mail": "a@example.com"}), Welcome(), queue=True))

    class Stranger:
        id = 1

    with pytest.raises(InvalidRecipientError):
        run(qenv.manager.send(Stranger(), Welcome(), queue=True))
    with pytest.raises(UnknownNotificationError):
        run(qenv.manager.send(FakeUser(), AllChannels(), queue=True))  # not a trusted, registered class

    class Rich(Notification):
        def __init__(self, thing: Any) -> None:
            self.thing = thing

    qenv.manager.register(Rich)
    with pytest.raises(Exception) as exc:
        run(qenv.manager.send(FakeUser(), Rich(object()), queue=True))
    assert not isinstance(exc.value, NotificationDeliveryError)
    with pytest.raises(Exception):
        run(qenv.manager.send(FakeUser(), Rich({"api_key": "k"}), queue=True))


def test_worker_never_rebuilds_untrusted_names(qenv) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(UnknownNotificationError):
        run(qenv.manager.deliver_queued("os.system", {}, "fake_user", "1", "database", "id"))
    with pytest.raises(InvalidRecipientError):
        run(qenv.manager.deliver_queued("Welcome", {}, "unknown_type", "1", "database", "id"))
    from fastapi_modular_framework.notifications.exceptions import RecipientNotFoundError

    with pytest.raises(RecipientNotFoundError):
        run(qenv.manager.deliver_queued("Welcome", {}, "fake_user", "404", "database", "id"))


def test_queue_disabled_still_sends_synchronously_and_queue_true_is_a_clear_error(manager, mail) -> None:  # type: ignore[no-untyped-def]
    assert run(manager.send(FakeUser(), Welcome())).ok
    with pytest.raises(NotificationConfigurationError):
        run(manager.send(FakeUser(), Welcome(), queue=True))


def test_queue_by_default_flag(qenv) -> None:  # type: ignore[no-untyped-def]
    qenv.manager.queue_by_default = True
    assert run(qenv.manager.send(FakeUser(), Welcome())).channels[0].status == "queued"
    assert run(qenv.manager.send(FakeUser(), Welcome(), queue=False)).channels[0].status == "sent"


# ---- 10. provider / DI / isolation ---------------------------------------------------------------


def app_with(tmp_path: Path, provider: type[NotificationServiceProvider] = NotificationServiceProvider, **overrides: Any) -> FastAPI:
    db = tmp_path / "app.db"
    import fastapi_modular_framework.notifications.models  # noqa: F401
    import fastapi_modular_framework.queue.models  # noqa: F401

    eng = create_engine(f"sqlite:///{db}")
    Base.metadata.create_all(eng, tables=[Base.metadata.tables[t] for t in ("notifications", "queued_jobs", "failed_jobs")])
    eng.dispose()
    settings = make_settings(DATABASE_URL=f"sqlite:///{db}", NOTIFICATIONS_ENABLED=True, **overrides)
    providers = tuple(provider if p is NotificationServiceProvider else p for p in PROVIDERS)
    return create_application(settings, provider_classes=providers)


def test_provider_order_and_registration() -> None:
    names = [p.__name__ for p in PROVIDERS]
    assert names.index("SchedulerServiceProvider") < names.index("NotificationServiceProvider") < names.index("EventServiceProvider")
    assert names[-1] == "EventServiceProvider"


def test_manager_is_resolved_from_di_with_default_channel(tmp_path: Path) -> None:
    class P(NotificationServiceProvider):
        NOTIFICATIONS = (Welcome,)

    app = app_with(tmp_path, P)
    mgr = app.state.container.resolve(NotificationManager)
    assert mgr is app.state.container.resolve(NotificationManager)
    assert mgr.channels.names() == ("database",) and mgr.registry.names() == ("Welcome",) and "user" in mgr.notifiable_types()
    assert mgr.gateway is None  # queue disabled: no gateway and no queue imports needed
    app.state.providers.shutdown_all()


def test_enabled_channels_follow_settings(tmp_path: Path) -> None:
    class P(NotificationServiceProvider):
        MAIL_DRIVERS = {"fake": lambda s: FakeMail()}
        PUSH_DRIVERS = {"fakepush": lambda s: FakePush()}

    app = app_with(tmp_path, P, MAIL_DRIVER="fake", PUSH_DRIVER="fakepush")
    names = app.state.container.resolve(NotificationManager).channels.names()
    assert set(names) == {"database", "mail", "push"}
    app.state.providers.shutdown_all()


def test_default_channel_must_be_enabled(tmp_path: Path) -> None:
    with pytest.raises(NotificationConfigurationError):
        app = app_with(tmp_path, NOTIFICATION_DEFAULT_CHANNEL="mail")
        app.state.container.resolve(NotificationManager)


def test_unknown_mail_driver_fails_clearly(tmp_path: Path) -> None:
    with pytest.raises(NotificationConfigurationError):
        app = app_with(tmp_path, MAIL_DRIVER="carrier")
        app.state.container.resolve(NotificationManager)


def test_shutdown_closes_channels(tmp_path: Path) -> None:
    drivers: list[FakeMail] = []

    class P(NotificationServiceProvider):
        MAIL_DRIVERS = {"fake": lambda s: drivers.append(FakeMail()) or drivers[-1]}

    app = app_with(tmp_path, P, MAIL_DRIVER="fake")
    app.state.container.resolve(NotificationManager)
    app.state.providers.shutdown_all()
    assert drivers[0].closed


def test_queue_enabled_registers_job_and_gateway(tmp_path: Path) -> None:
    app = app_with(tmp_path, QUEUE_ENABLED=True)
    mgr = app.state.container.resolve(NotificationManager)
    assert isinstance(mgr.gateway, QueueNotificationGateway)
    assert "notifications.deliver" in app.state.container.resolve(QueueManager).registry.names()
    app.state.providers.shutdown_all()


def test_applications_are_isolated(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    one, two = app_with(tmp_path / "a"), app_with(tmp_path / "b", NOTIFICATION_DEFAULT_CHANNEL="database")
    m1, m2 = one.state.container.resolve(NotificationManager), two.state.container.resolve(NotificationManager)
    assert m1 is not m2 and m1.registry is not m2.registry and m1.channels is not m2.channels
    m1.register(Welcome)
    assert m2.registry.names() == ()
    one.state.providers.shutdown_all()
    two.state.providers.shutdown_all()


def test_disabled_registers_nothing(tmp_path: Path) -> None:
    settings = make_settings(DATABASE_URL=f"sqlite:///{tmp_path / 'x.db'}")
    app = create_application(settings)
    assert not app.state.container.has(NotificationManager)
    app.state.providers.shutdown_all()


# ---- 11. optional dependencies (clean subprocess) --------------------------------------------------


def test_disabled_app_imports_no_notification_code() -> None:
    code = (
        "import sys, os\n"
        "os.environ.update(ENVIRONMENT='testing')\n"
        "from tests.helpers import make_settings\n"
        "from fastapi_modular_framework.core.application import create_application\n"
        "app = create_application(make_settings(DATABASE_URL='sqlite:///:memory:'))\n"
        "bad = [m for m in sys.modules if m.startswith(('fastapi_modular_framework.notifications', 'jinja2', 'firebase_admin', 'smtplib')) and m != 'fastapi_modular_framework.notifications']\n"
        "print('LOADED', bad)\n"
    )
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert "LOADED []" in out.stdout, out.stdout + out.stderr


def test_package_import_is_lazy() -> None:
    code = "import sys, fastapi_modular_framework.notifications as n; assert 'fastapi_modular_framework.notifications.manager' not in sys.modules; n.Notification; print('ok')"
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert out.stdout.strip() == "ok", out.stderr
    with pytest.raises(AttributeError):
        import fastapi_modular_framework.notifications as n

        n.DoesNotExist  # noqa: B018


def test_enabled_without_mail_never_imports_jinja_or_smtp() -> None:
    code = (
        "import sys, tempfile\n"
        "from tests.helpers import make_settings\n"
        "from fastapi_modular_framework.core.application import create_application\n"
        "from fastapi_modular_framework.notifications.manager import NotificationManager\n"
        "app = create_application(make_settings(DATABASE_URL='sqlite:///' + tempfile.mkdtemp() + '/d.db', NOTIFICATIONS_ENABLED=True))\n"
        "app.state.container.resolve(NotificationManager)\n"
        "print('LOADED', [m for m in ('jinja2', 'firebase_admin', 'redis') if m in sys.modules])\n"
    )
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert "LOADED []" in out.stdout, out.stdout + out.stderr


# ---- 12. security -------------------------------------------------------------------------------------


def test_secrets_are_never_exposed_by_settings_or_errors() -> None:
    s = make_settings(MAIL_DRIVER="smtp", MAIL_HOST="h", MAIL_FROM_ADDRESS="a@example.com", MAIL_USERNAME="u", MAIL_PASSWORD="pa55w0rd-secret")
    assert "pa55w0rd-secret" not in repr(s) and "pa55w0rd-secret" not in str(s.model_dump()) and "pa55w0rd-secret" not in s.model_dump_json()


def test_delivery_logs_do_not_contain_message_contents(factory) -> None:  # type: ignore[no-untyped-def]
    class Boom(MailDriver):
        async def send(self, to: str, message: MailMessage) -> None:
            raise RuntimeError(f"smtp said: {message.body}")

    class Secretive(Notification):
        def via(self, n: Any) -> list[str]:
            return ["mail"]

        def to_mail(self, n: Any) -> dict[str, Any]:
            return {"subject": "s", "body": "TOP-SECRET-BODY"}

    records: list[str] = []

    class H(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(self.format(record))

    logger = logging.getLogger("fastapi_modular_framework.notifications")
    handler, old_level, old_disabled = H(), logger.level, logger.disabled
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.disabled = False
    for name in ("fastapi_modular_framework.notifications.dispatcher",):
        logging.getLogger(name).disabled = False
    try:
        mgr = build_manager(factory, Boom())
        result = run(mgr.send(FakeUser(), Secretive(), raise_on_failure=False))
    finally:
        logger.removeHandler(handler)
        logger.setLevel(old_level)
        logger.disabled = old_disabled
    assert "TOP-SECRET-BODY" not in " ".join(records) and "TOP-SECRET-BODY" not in repr(result)
    assert "ann@example.com" not in " ".join(records)


def test_recipient_identity_never_includes_address() -> None:
    r = recipient_of(FakeUser(5))
    assert (r.type, r.id) == ("fake_user", "5") and "example.com" not in repr(r)
    assert recipient_of(AnonymousNotifiable({"mail": "a@example.com"})).anonymous


def test_timestamps_are_utc_aware(manager, factory) -> None:  # type: ignore[no-untyped-def]
    run(manager.send(FakeUser(), Welcome()))
    service = NotificationService(NotificationRepository(factory()))
    item = service.list_for(FakeUser()).items[0]
    assert item.created_at.utcoffset() == timezone.utc.utcoffset(None)


# ---- 13. migration ----------------------------------------------------------------------------------------


def test_migration_file_and_head() -> None:
    path = ROOT / "src/fastapi_modular_framework/notifications/migrations/0007_create_notifications_table.py"
    text = path.read_text()
    assert '"0007_create_notifications_table"' in text and '"0006_create_scheduler_tables"' in text
    ini = (ROOT / "alembic.ini").read_text()
    assert "app/notifications/migrations" in ini


def test_core_migrations_unchanged() -> None:
    result = subprocess.run(["md5sum", "-c", "/tmp/migrations.md5"], cwd=ROOT, capture_output=True, text=True)
    if result.returncode == 0 or "No such file" not in result.stderr:
        assert "FAILED" not in result.stdout + result.stderr


# ---- 14. CLI & code generation -----------------------------------------------------------------------------


@pytest.fixture
def cli_project(tmp_path: Path) -> Path:
    project = tmp_path / "proj"
    project.mkdir()
    make_app_project(project, "jobs", "notification_types")
    (project / ".env").write_text(f"ENVIRONMENT=testing\nDATABASE_URL=sqlite:///{project / 'n.db'}\nNOTIFICATIONS_ENABLED=true\n")
    return project


def manage(project: Path, *args: str, timeout: int = 90) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("QUEUE_", "DATABASE_", "SCHEDULER_", "NOTIFICATION", "MAIL_", "SMS_", "PUSH_"))}
    return subprocess.run([sys.executable, "manage.py", *args], cwd=project, capture_output=True, text=True, env=env, timeout=timeout)


def test_cli_commands_are_registered_and_menu_unchanged() -> None:
    from fastapi_modular_framework.cli.registry import get_command_specs

    names = {s.name for s in get_command_specs()}
    assert {"make:notification", "notification:check", "notification:channels"} <= names


def test_cli_end_to_end(cli_project: Path) -> None:
    assert manage(cli_project, "migrate").returncode == 0
    eng = create_engine(f"sqlite:///{cli_project / 'n.db'}")
    try:
        assert "notifications" in inspect(eng).get_table_names()
    finally:
        eng.dispose()
    assert "0007_create_notifications_table" in manage(cli_project, "migrate:status").stdout
    channels = manage(cli_project, "notification:channels")
    assert channels.returncode == 0 and "database" in channels.stdout and "(default)" in channels.stdout, channels.stdout + channels.stderr
    check = manage(cli_project, "notification:check")
    assert check.returncode == 0 and "Channel database: OK" in check.stdout, check.stdout + check.stderr


def test_cli_check_fails_when_database_missing(cli_project: Path) -> None:
    check = manage(cli_project, "notification:check")  # tables were never migrated
    assert check.returncode != 0 and "Channel database: Failed" in check.stdout + check.stderr


def test_cli_disabled(cli_project: Path) -> None:
    (cli_project / ".env").write_text(f"ENVIRONMENT=testing\nDATABASE_URL=sqlite:///{cli_project / 'n.db'}\n")
    assert "disabled" in manage(cli_project, "notification:channels").stdout
    check = manage(cli_project, "notification:check")
    assert check.returncode == 0 and "Enabled: no" in check.stdout


def test_cli_check_reports_mail_failure_without_secret(cli_project: Path) -> None:
    (cli_project / ".env").write_text(
        f"ENVIRONMENT=testing\nDATABASE_URL=sqlite:///{cli_project / 'n.db'}\nNOTIFICATIONS_ENABLED=true\n"
        "MAIL_DRIVER=smtp\nMAIL_HOST=127.0.0.1\nMAIL_PORT=1\nMAIL_FROM_ADDRESS=a@example.com\nMAIL_USERNAME=user\nMAIL_PASSWORD=sup3r-s3cret\nMAIL_TIMEOUT=2\n"
    )
    assert manage(cli_project, "migrate").returncode == 0
    check = manage(cli_project, "notification:check")
    combined = check.stdout + check.stderr
    assert check.returncode != 0 and "Channel mail: Failed" in combined and "sup3r-s3cret" not in combined
    assert "password=configured" in combined


def test_make_notification_generates_compilable_file(cli_project: Path) -> None:
    result = manage(cli_project, "make:notification", "invoice paid")
    assert result.returncode == 0, result.stdout + result.stderr
    target = cli_project / "app/notification_types/invoice_paid.py"
    assert target.is_file() and (cli_project / "app/notification_types/__init__.py").is_file()
    compile(target.read_text(), str(target), "exec")
    code = (
        "import sys; sys.path.insert(0, '.')\n"
        "from app.notification_types.invoice_paid import InvoicePaidNotification as N\n"
        "from fastapi_modular_framework.notifications.registry import NotificationRegistry\n"
        "r = NotificationRegistry(); r.register(N); print(r.names(), N().to_database(None))\n"
    )
    out = subprocess.run([sys.executable, "-c", code], cwd=cli_project, capture_output=True, text=True)
    assert "InvoicePaidNotification" in out.stdout, out.stderr
    again = manage(cli_project, "make:notification", "InvoicePaid")
    assert again.returncode != 0 and "exists" in (again.stdout + again.stderr).lower()
    assert manage(cli_project, "make:notification", "InvoicePaid", "--force").returncode == 0


@pytest.mark.parametrize("bad", ["../evil", "a/b", "1abc", "class", "x" * 100, "", "bad;name", "..\\win"])
def test_make_notification_rejects_bad_names(cli_project: Path, bad: str) -> None:
    result = manage(cli_project, "make:notification", bad)
    assert result.returncode != 0
    assert not (cli_project / "app/evil.py").exists() and not list(cli_project.glob("**/evil*.py"))


def test_interactive_make_menu_has_no_notification_entry() -> None:
    text = (ROOT / "src/fastapi_modular_framework/cli/commands/make_menu.py").read_text().lower()
    assert "notification" not in text
