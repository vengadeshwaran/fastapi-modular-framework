"""HTTP assertions for the framework's response conventions.

Only checks that need framework knowledge live here (error envelope, request id, rate-limit headers,
field-level validation errors); plain comparisons should use ``assert`` directly. Every failure message
shows the status, the relevant part of the body and what was expected.
"""

from typing import Any

from fastapi_modular_framework.testing.http import httpx
from fastapi_modular_framework.testing.exceptions import FakeAssertionError  # noqa: F401 - re-export for convenience

ENVELOPE_KEYS = {"success", "message", "error_code", "details", "detail"}


def _body(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return response.text[:300]


def _fail(response: httpx.Response, expectation: str) -> None:
    raise AssertionError(f"{expectation}\n  status: {response.status_code}\n  body: {_body(response)!r}")


def assert_response_status(response: httpx.Response, expected: int) -> None:
    if response.status_code != expected:
        _fail(response, f"Expected HTTP {expected}, got {response.status_code}.")


def assert_json_contains(response: httpx.Response, expected: dict[str, Any]) -> None:
    """The JSON object contains every ``key: value`` of ``expected`` (extra keys are fine; nested dicts match recursively)."""
    body = _body(response)
    if not isinstance(body, dict):
        _fail(response, "Expected a JSON object body.")
    missing = _diff(body, expected, "")
    if missing:
        _fail(response, "JSON body does not contain the expected data: " + "; ".join(missing))


def _diff(actual: Any, expected: dict[str, Any], path: str) -> list[str]:
    problems: list[str] = []
    for key, value in expected.items():
        here = f"{path}{key}"
        if not isinstance(actual, dict) or key not in actual:
            problems.append(f"{here} is missing")
        elif isinstance(value, dict) and isinstance(actual[key], dict):
            problems.extend(_diff(actual[key], value, here + "."))
        elif actual[key] != value:
            problems.append(f"{here} is {actual[key]!r}, expected {value!r}")
    return problems


def assert_error_envelope(response: httpx.Response, *, status: int | None = None, error_code: str | None = None) -> None:
    """The standard ``{success: false, message, error_code, details, detail}`` error body."""
    if status is not None:
        assert_response_status(response, status)
    body = _body(response)
    if not isinstance(body, dict) or not ENVELOPE_KEYS <= body.keys() or body.get("success") is not False:
        _fail(response, f"Expected the standard error envelope with keys {sorted(ENVELOPE_KEYS)} and success=false.")
    if error_code is not None and body["error_code"] != error_code:
        _fail(response, f"Expected error_code {error_code!r}, got {body['error_code']!r}.")


def assert_validation_error(response: httpx.Response, field: str | None = None) -> None:
    """A 422 envelope; with ``field`` it must report an error located at that field."""
    assert_error_envelope(response, status=422, error_code="VALIDATION_ERROR")
    if field is None:
        return
    errors = _body(response).get("details") or []
    fields = [str(part) for error in errors for part in (error.get("loc") or [])]
    if field not in fields:
        _fail(response, f"Expected a validation error for field {field!r}; error locations: {fields}.")


def assert_request_id_present(response: httpx.Response) -> str:
    request_id = response.headers.get("x-request-id")
    if not request_id:
        _fail(response, "Expected an X-Request-ID response header.")
    return request_id


def assert_rate_limited(response: httpx.Response, *, retry_after: int | None = None) -> None:
    """A 429 with ``Retry-After`` and the ``RateLimit-*`` headers, in the standard envelope."""
    assert_error_envelope(response, status=429, error_code="TOO_MANY_REQUESTS")
    missing = [h for h in ("retry-after", "ratelimit-limit", "ratelimit-remaining", "ratelimit-reset") if h not in response.headers]
    if missing:
        _fail(response, f"429 response lacks header(s): {missing}.")
    if not response.headers["retry-after"].isdigit() or int(response.headers["retry-after"]) < 1:
        _fail(response, f"Retry-After must be a positive integer, got {response.headers['retry-after']!r}.")
    if retry_after is not None and int(response.headers["retry-after"]) != retry_after:
        _fail(response, f"Expected Retry-After {retry_after}, got {response.headers['retry-after']}.")


def assert_not_rate_limited(response: httpx.Response) -> None:
    if response.status_code == 429:
        _fail(response, "Expected the request not to be rate limited.")


def assert_unauthorized(response: httpx.Response) -> None:
    assert_response_status(response, 401)


def assert_forbidden(response: httpx.Response) -> None:
    assert_response_status(response, 403)
