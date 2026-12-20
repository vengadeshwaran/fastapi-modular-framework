"""Tests for the global exception handling architecture."""

from fastapi import APIRouter, HTTPException
from fastapi.testclient import TestClient
from pydantic import BaseModel
import pytest
from sqlalchemy.exc import SQLAlchemyError

from fastapi_modular_framework.core.application import create_application
from fastapi_modular_framework.framework.exceptions import (
    AppException,
    AuthenticationException,
    AuthorizationException,
    ConflictException,
    DatabaseException,
    ResourceNotFoundException,
    ValidationException,
)
from tests.helpers import make_settings


class Payload(BaseModel):
    email: str
    password: str


def _client(**settings: object) -> TestClient:
    app = create_application(make_settings(**settings))
    router = APIRouter()

    @router.get("/_raise/{kind}")
    def raise_it(kind: str) -> None:
        raise {
            "notfound": ResourceNotFoundException("Widget not found", details={"id": 7}),
            "auth": AuthenticationException(),
            "forbidden": AuthorizationException(),
            "conflict": ConflictException("dup"),
            "validation": ValidationException(details=[{"loc": ["x"]}]),
            "dbapp": DatabaseException(),
            "custom": AppException("teapot", error_code="TEAPOT"),
            "http": HTTPException(status_code=404, detail="Legacy missing"),
            "http_headers": HTTPException(401, "nope", headers={"WWW-Authenticate": "Bearer"}),
            "sqlalchemy": SQLAlchemyError("SELECT secret FROM t WHERE pw='hunter2'"),
            "boom": RuntimeError("secret internal detail /etc/passwd"),
        }[kind]

    @router.post("/_validate")
    def validate(body: Payload) -> None: ...

    app.include_router(router)
    return TestClient(app, raise_server_exceptions=False)


def _assert_envelope(body: dict, code: str, message: str | None = None) -> None:
    assert set(body) >= {"success", "message", "error_code", "details"}
    assert body["success"] is False
    assert body["error_code"] == code
    if message is not None:
        assert body["message"] == message


@pytest.mark.parametrize(
    ("kind", "status", "code"),
    [
        ("notfound", 404, "RESOURCE_NOT_FOUND"),
        ("auth", 401, "AUTHENTICATION_FAILED"),
        ("forbidden", 403, "FORBIDDEN"),
        ("conflict", 409, "CONFLICT"),
        ("validation", 422, "VALIDATION_ERROR"),
        ("dbapp", 500, "DATABASE_ERROR"),
        ("custom", 500, "TEAPOT"),
        ("http", 404, "RESOURCE_NOT_FOUND"),
    ],
)
def test_app_and_http_exceptions_use_standard_envelope(
    kind: str, status: int, code: str
) -> None:
    response = _client().get(f"/_raise/{kind}")
    assert response.status_code == status
    _assert_envelope(response.json(), code)


def test_resource_not_found_example_matches_spec() -> None:
    body = _client().get("/_raise/notfound").json()
    assert body["message"] == "Widget not found"
    assert body["details"] == {"id": 7}


def test_legacy_detail_key_preserved_for_http_exceptions() -> None:
    body = _client().get("/_raise/http").json()
    assert body["detail"] == "Legacy missing"
    assert body["message"] == "Legacy missing"


def test_authentication_error_keeps_www_authenticate_header() -> None:
    assert _client().get("/_raise/auth").headers["www-authenticate"] == "Bearer"
    assert _client().get("/_raise/http_headers").headers["www-authenticate"] == "Bearer"


def test_validation_errors_keep_field_details_but_not_input() -> None:
    response = _client().post("/_validate", json={"email": "a@b.c", "password": 123})
    body = response.json()
    assert response.status_code == 422
    _assert_envelope(body, "VALIDATION_ERROR", "Validation failed.")
    assert body["details"][0]["loc"] == ["body", "password"]
    assert body["detail"] == body["details"]
    assert all("input" not in err for err in body["details"])
    assert "123" not in response.text


def test_database_error_hides_sql_and_parameters() -> None:
    response = _client().get("/_raise/sqlalchemy")
    assert response.status_code == 500
    _assert_envelope(response.json(), "DATABASE_ERROR", "An internal database error occurred.")
    assert "hunter2" not in response.text and "SELECT" not in response.text


def test_unexpected_error_hides_internals_and_stack_trace() -> None:
    response = _client(DEBUG=False).get("/_raise/boom")
    assert response.status_code == 500
    body = response.json()
    _assert_envelope(body, "INTERNAL_SERVER_ERROR", "Internal server error.")
    assert body["details"] is None
    assert "passwd" not in response.text and "Traceback" not in response.text


def test_unexpected_error_is_logged_with_traceback(caplog: pytest.LogCaptureFixture) -> None:
    client = _client()
    with caplog.at_level("ERROR"):
        client.get("/_raise/boom")
    records = [r for r in caplog.records if r.exc_info]
    assert records and records[0].exc_info[0] is RuntimeError


def test_error_responses_carry_request_id() -> None:
    response = _client().get("/_raise/notfound", headers={"X-Request-ID": "abc-123"})
    assert response.headers["x-request-id"] == "abc-123"
    unexpected = _client().get("/_raise/boom", headers={"X-Request-ID": "abc-124"})
    assert unexpected.headers["x-request-id"] == "abc-124"


def test_unknown_route_uses_envelope() -> None:
    response = _client().get("/does-not-exist")
    assert response.status_code == 404
    _assert_envelope(response.json(), "RESOURCE_NOT_FOUND")


# ---- HTTPException detail serialization -------------------------------------

from fastapi_modular_framework.framework.exception_handlers import sanitize_details  # noqa: E402


class _Internal:
    def __repr__(self) -> str:
        return "<Internal secret=hunter2 path=/etc/shadow>"


def _http_client(detail: object, status: int = 400) -> TestClient:
    app = create_application(make_settings())
    router = APIRouter()

    @router.get("/_http")
    def raise_http() -> None:
        raise HTTPException(status_code=status, detail=detail)  # type: ignore[arg-type]

    app.include_router(router)
    return TestClient(app, raise_server_exceptions=False)


def test_string_detail_4xx_preserved_for_backward_compatibility() -> None:
    body = _http_client("Email already used", 409).get("/_http").json()
    assert body["detail"] == "Email already used" == body["message"]
    assert body["error_code"] == "CONFLICT"


def test_string_detail_with_credentials_is_redacted() -> None:
    response = _http_client("bad request password=hunter2").get("/_http")
    assert "hunter2" not in response.text


def test_5xx_http_exception_detail_is_never_echoed(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level("ERROR"):
        response = _http_client(
            "psycopg.OperationalError: host=10.0.0.5 password=hunter2", 503
        ).get("/_http")
    assert response.status_code == 503
    body = response.json()
    assert body["message"] == "Internal server error."
    assert body["detail"] == "Internal server error."
    assert body["error_code"] == "INTERNAL_SERVER_ERROR"
    assert "10.0.0.5" not in response.text and "hunter2" not in response.text
    # the original is still available to operators, redacted
    assert any("10.0.0.5" in r.getMessage() for r in caplog.records)


def test_dict_detail_is_sanitized_and_kept_in_details_and_detail() -> None:
    response = _http_client(
        {"reason": "nope", "password": "hunter2", "nested": {"api_key": "k", "n": 1}}
    ).get("/_http")
    body = response.json()
    assert response.status_code == 400
    assert body["message"] == "Bad Request"
    assert body["details"] == body["detail"]
    assert body["details"] == {
        "reason": "nope",
        "password": "[REDACTED]",
        "nested": {"api_key": "[REDACTED]", "n": 1},
    }


def test_list_detail_is_supported() -> None:
    body = _http_client(["a", {"token": "t"}], 422).get("/_http").json()
    assert body["details"] == ["a", {"token": "[REDACTED]"}]


def test_non_serializable_detail_objects_do_not_crash_or_leak() -> None:
    response = _http_client({"obj": _Internal(), "exc": ValueError("secret=hunter2")}).get("/_http")
    assert response.status_code == 400
    assert response.json()["details"] == {"obj": "<_Internal>", "exc": "<ValueError>"}
    assert "hunter2" not in response.text and "shadow" not in response.text


def test_deeply_nested_detail_is_truncated() -> None:
    deep: object = "leaf"
    for _ in range(50):
        deep = {"x": deep}
    assert "<truncated>" in str(sanitize_details(deep))


def test_none_detail_falls_back_to_status_phrase() -> None:
    body = _http_client(None, 404).get("/_http").json()
    assert body["message"] == "Not Found"


def test_header_values_with_newlines_are_dropped() -> None:
    app = create_application(make_settings())
    router = APIRouter()

    @router.get("/_hdr")
    def hdr() -> None:
        raise HTTPException(401, "no", headers={"X-Bad": "a\r\nSet-Cookie: x=1", "X-Ok": "1"})

    app.include_router(router)
    response = TestClient(app, raise_server_exceptions=False).get("/_hdr")
    assert "x-bad" not in response.headers and response.headers["x-ok"] == "1"
    assert "set-cookie" not in response.headers


def test_app_exception_details_and_message_are_sanitized() -> None:
    app = create_application(make_settings())
    router = APIRouter()

    @router.get("/_app")
    def raise_app() -> None:
        raise ConflictException("dup token=abc123", details={"password": "x", "obj": object()})

    app.include_router(router)
    body = TestClient(app, raise_server_exceptions=False).get("/_app").json()
    assert "abc123" not in body["message"]
    assert body["details"]["password"] == "[REDACTED]"
    assert body["details"]["obj"] == "<object>"
