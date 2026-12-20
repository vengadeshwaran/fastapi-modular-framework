"""Tests for middleware registration and behaviour."""

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from fastapi_modular_framework.core.application import create_application
from fastapi_modular_framework.core.middleware import build_middleware_stack, register_middleware
from tests.helpers import make_settings


def _names(app: FastAPI) -> list[str]:
    return [m.cls.__name__ for m in app.user_middleware]


def test_stack_order_outermost_first() -> None:
    names = [s.name for s in build_middleware_stack(make_settings(CORS_ORIGINS="https://a.com"))]
    assert names == ["request_id", "request_logging", "security_headers", "cors"]


def test_cors_only_registered_when_origins_configured() -> None:
    assert "CORSMiddleware" not in _names(create_application(make_settings()))
    assert "CORSMiddleware" in _names(
        create_application(make_settings(CORS_ORIGINS="https://a.com"))
    )


def test_application_middleware_order_matches_documentation() -> None:
    app = create_application(make_settings(CORS_ORIGINS="https://a.com"))
    assert _names(app) == [
        "RequestIDMiddleware",
        "RequestLoggingMiddleware",
        "SecurityHeadersMiddleware",
        "CORSMiddleware",
    ]


def test_duplicate_registration_is_rejected() -> None:
    app = create_application(make_settings())
    with pytest.raises(RuntimeError, match="already registered"):
        register_middleware(app, make_settings())
    assert len(app.user_middleware) == 3


def test_request_id_generated_and_echoed() -> None:
    client = TestClient(create_application(make_settings()))
    generated = client.get("/").headers["x-request-id"]
    assert len(generated) == 32
    assert client.get("/", headers={"X-Request-ID": "trace-1.2_x"}).headers["x-request-id"] == "trace-1.2_x"


def test_unsafe_inbound_request_id_replaced() -> None:
    client = TestClient(create_application(make_settings()))
    response = client.get("/", headers={"X-Request-ID": "bad id\twith spaces<script>"})
    assert response.headers["x-request-id"] != "bad id\twith spaces<script>"
    assert len(response.headers["x-request-id"]) == 32


def test_security_headers_present_and_hsts_only_in_production() -> None:
    dev = TestClient(create_application(make_settings())).get("/")
    assert dev.headers["x-content-type-options"] == "nosniff"
    assert dev.headers["x-frame-options"] == "DENY"
    assert dev.headers["referrer-policy"] == "no-referrer"
    assert "strict-transport-security" not in dev.headers

    from pydantic import SecretStr

    prod = make_settings(
        ENVIRONMENT="production",
        DATABASE_PASSWORD=SecretStr("pw"),
        JWT_SECRET_KEY=SecretStr("9f8e7d6c5b4a3928172635445362718099aabbccddeeff"),
    )
    assert "strict-transport-security" in TestClient(create_application(prod)).get("/").headers


def test_timing_header_present() -> None:
    header = TestClient(create_application(make_settings())).get("/").headers["x-process-time"]
    assert header.endswith("ms") and float(header[:-2]) >= 0


def test_cors_headers_for_allowed_origin_only() -> None:
    client = TestClient(create_application(make_settings(CORS_ORIGINS="https://a.com")))
    ok = client.get("/", headers={"Origin": "https://a.com"})
    assert ok.headers["access-control-allow-origin"] == "https://a.com"
    other = client.get("/", headers={"Origin": "https://evil.com"})
    assert "access-control-allow-origin" not in other.headers


def test_request_log_has_path_status_but_no_query_or_secrets(
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = TestClient(create_application(make_settings()))
    with caplog.at_level("INFO", logger="app.request"):
        client.get("/?token=supersecret", headers={"Authorization": "Bearer abc.def.ghi"})
    record = next(r for r in caplog.records if r.name == "app.request")
    assert record.path == "/" and record.status_code == 200 and record.method == "GET"
    ours = " ".join(r.getMessage() for r in caplog.records if r.name == "app.request")
    assert "supersecret" not in ours and "abc.def.ghi" not in ours
