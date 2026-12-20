"""Tests for the logging architecture."""

import io
import json
import logging

import pytest

from fastapi_modular_framework.framework.logging import (
    ConsoleFormatter,
    JsonFormatter,
    configure_logging,
    redact,
    request_id_ctx,
)

MARKER = "_app_framework_handler"


@pytest.fixture(autouse=True)
def restore_root_logger():  # type: ignore[no-untyped-def]
    root = logging.getLogger()
    saved_handlers, saved_level = list(root.handlers), root.level
    yield
    root.handlers[:] = saved_handlers
    root.setLevel(saved_level)


def _ours() -> list[logging.Handler]:
    return [h for h in logging.getLogger().handlers if getattr(h, MARKER, False)]


def _capture(fmt: str) -> io.StringIO:
    configure_logging("DEBUG", fmt)
    stream = io.StringIO()
    _ours()[0].setStream(stream)  # type: ignore[attr-defined]
    return stream


def test_configure_is_idempotent_and_applies_level() -> None:
    configure_logging("INFO", "console")
    configure_logging("WARNING", "json")
    assert len(_ours()) == 1
    assert logging.getLogger().level == logging.WARNING
    assert isinstance(_ours()[0].formatter, JsonFormatter)


def test_console_formatter_selected() -> None:
    configure_logging("INFO", "console")
    assert isinstance(_ours()[0].formatter, ConsoleFormatter)


def test_json_output_is_structured_with_request_id() -> None:
    stream = _capture("json")
    token = request_id_ctx.set("req-42")
    try:
        logging.getLogger("t").info("hello %s", "world")
    finally:
        request_id_ctx.reset(token)
    data = json.loads(stream.getvalue())
    assert data["message"] == "hello world"
    assert data["level"] == "INFO"
    assert data["request_id"] == "req-42"
    assert "timestamp" in data


def test_json_includes_exception_info() -> None:
    stream = _capture("json")
    try:
        raise ValueError("kaput")
    except ValueError:
        logging.getLogger("t").exception("failed")
    data = json.loads(stream.getvalue())
    assert "ValueError: kaput" in data["exception"]


def test_console_output_has_request_id_placeholder() -> None:
    stream = _capture("console")
    logging.getLogger("t").warning("careful")
    assert "[-]" in stream.getvalue() and "careful" in stream.getvalue()


@pytest.mark.parametrize(
    "raw",
    [
        "login password=hunter2 ok",
        'body {"password": "hunter2"}',
        "Authorization: Bearer eyJhbGciOi.payload.sig",
        "token=hunter2&x=1",
        "connect postgresql://user:hunter2@db:5432/x",
    ],
)
def test_redaction_masks_credentials(raw: str) -> None:
    out = redact(raw)
    assert "hunter2" not in out and "eyJhbGciOi" not in out
    assert "[REDACTED]" in out


def test_redaction_leaves_normal_text_alone() -> None:
    assert redact("GET /api/v1/users -> 200") == "GET /api/v1/users -> 200"


def test_handler_redacts_logged_secrets_end_to_end() -> None:
    stream = _capture("console")
    logging.getLogger("t").info("user logged in password=%s", "hunter2")
    assert "hunter2" not in stream.getvalue()


# ---- traceback & record-safety --------------------------------------------

SECRETS = [
    "hunter2",
    "s3cr3tT0ken",
    "sk-live-abcdef123456",
    "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2ln",
    "dbpass99",
]


def _boom() -> None:
    password = "hunter2"  # noqa: F841 - local var must not leak either way
    raise RuntimeError(
        "login failed password=hunter2 "
        "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2ln "
        "api_key=sk-live-abcdef123456 refresh_token: s3cr3tT0ken "
        "dsn=postgresql+psycopg://appuser:dbpass99@db.internal:5432/app"
    )


def _log_exception(stream_format: str) -> str:
    stream = _capture(stream_format)
    try:
        _boom()
    except RuntimeError:
        logging.getLogger("t").exception("request failed token=%s", "s3cr3tT0ken")
    return stream.getvalue()


@pytest.mark.parametrize("fmt", ["console", "json"])
def test_tracebacks_and_messages_are_redacted(fmt: str) -> None:
    output = _log_exception(fmt)
    for secret in SECRETS:
        assert secret not in output, f"{secret!r} leaked in {fmt} output"
    assert "[REDACTED]" in output
    # Still useful for debugging:
    assert "RuntimeError" in output and "_boom" in output
    assert "login failed" in output and "db.internal" in output


def test_json_traceback_is_in_exception_field_and_valid_json() -> None:
    data = json.loads(_log_exception("json"))
    assert "Traceback" in data["exception"]
    assert "hunter2" not in json.dumps(data)


@pytest.mark.parametrize("fmt", ["console", "json"])
def test_stack_info_is_redacted(fmt: str) -> None:
    stream = _capture(fmt)
    logging.getLogger("t").warning("here password=hunter2", stack_info=True)
    assert "hunter2" not in stream.getvalue()
    assert "test_stack_info_is_redacted" in stream.getvalue()


@pytest.mark.parametrize("fmt", ["console", "json"])
def test_formatting_does_not_mutate_shared_records(fmt: str) -> None:
    configure_logging("DEBUG", fmt)
    formatter = _ours()[0].formatter
    assert formatter is not None
    try:
        _boom()
    except RuntimeError:
        import sys

        exc_info = sys.exc_info()
    record = logging.LogRecord("t", logging.ERROR, __file__, 1, "pw password=%s", ("hunter2",), exc_info)
    before = (record.msg, record.args, record.exc_info, record.exc_text, record.__dict__.copy())
    formatter.format(record)
    assert (record.msg, record.args, record.exc_info, record.exc_text) == before[:4]
    assert record.__dict__ == before[4]
    # An unrelated handler with a plain formatter still sees the original data.
    assert "hunter2" in logging.Formatter("%(message)s").format(record)


def test_other_handlers_see_unmodified_records(caplog: pytest.LogCaptureFixture) -> None:
    configure_logging("DEBUG", "console")
    _ours()[0].setStream(io.StringIO())  # type: ignore[attr-defined]
    with caplog.at_level("INFO"):
        logging.getLogger("t").info("value password=%s", "hunter2")
    assert "hunter2" in caplog.records[-1].getMessage()


@pytest.mark.parametrize(
    "raw",
    [
        "Authorization: Token abc123secret",
        "authorization=Basic dXNlcjpwYXNz",
        "X-API-Key: abc123secret",
        "client_secret='abc123secret'",
        '{"jwt_secret_key": "abc123secret"}',
        "access_token=abc123secret&x=1",
        "postgresql://u:abc123secret@h/db",
        "host=h user=u password=abc123secret dbname=d",
    ],
)
def test_additional_credential_shapes_are_redacted(raw: str) -> None:
    assert "abc123secret" not in redact(raw) and "dXNlcjpwYXNz" not in redact(raw)
