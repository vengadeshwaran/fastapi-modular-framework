"""Global exception handlers producing one consistent error envelope.

Envelope::

    {"success": false, "message": "...", "error_code": "...", "details": null,
     "detail": "..."}

``detail`` duplicates ``message`` (or the validation error list) purely for
backward compatibility with clients written against FastAPI's default
``{"detail": ...}`` shape.
"""

from http import HTTPStatus
import logging
import re
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from fastapi_modular_framework.framework.exceptions import AppException
from fastapi_modular_framework.framework.logging import redact

logger = logging.getLogger(__name__)

REQUEST_ID_SCOPE_KEY = "request_id"

_STATUS_ERROR_CODES = {
    400: "BAD_REQUEST",
    401: "AUTHENTICATION_FAILED",
    403: "FORBIDDEN",
    404: "RESOURCE_NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    409: "CONFLICT",
    422: "VALIDATION_ERROR",
    429: "TOO_MANY_REQUESTS",
}


_MAX_DEPTH = 5
_SENSITIVE_KEY = re.compile(
    r"(?i)password|passwd|pwd|secret|token|api[_-]?key|authorization|credential|cookie"
)
_GENERIC_5XX = "Internal server error."


def sanitize_details(value: Any, _depth: int = 0) -> Any:
    """Make arbitrary error details JSON-safe and free of obvious secrets.

    * strings are passed through :func:`redact`
    * values under sensitive keys (password, token, ...) are masked
    * only JSON primitives, dicts and lists survive; any other object
      (exceptions, ORM models, ...) becomes ``"<TypeName>"`` so no repr or
      internal state is ever serialized
    * nesting is capped to avoid pathological payloads
    """
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return redact(value)
    if _depth >= _MAX_DEPTH:
        return "<truncated>"
    if isinstance(value, dict):
        return {
            str(k): "[REDACTED]"
            if _SENSITIVE_KEY.search(str(k))
            else sanitize_details(v, _depth + 1)
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple, set, frozenset)):
        return [sanitize_details(v, _depth + 1) for v in value]
    return f"<{type(value).__name__}>"


def _request_id(request: Request) -> str | None:
    state = request.scope.get("state") or {}
    return state.get(REQUEST_ID_SCOPE_KEY)


def error_response(
    request: Request,
    *,
    status_code: int,
    message: str,
    error_code: str,
    details: Any = None,
    legacy_detail: Any = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    """Build the standard error envelope."""
    headers = dict(headers or {})
    message = redact(message)
    details = sanitize_details(details)
    legacy_detail = sanitize_details(legacy_detail)
    request_id = _request_id(request)
    if request_id:
        headers.setdefault("X-Request-ID", request_id)
    body = {
        "success": False,
        "message": message,
        "error_code": error_code,
        "details": details,
        "detail": legacy_detail if legacy_detail is not None else message,
    }
    return JSONResponse(status_code=status_code, content=body, headers=headers)


def _sanitize_validation_errors(errors: Any) -> list[dict[str, Any]]:
    """Keep ``loc``/``msg``/``type`` and drop echoed input and context.

    FastAPI's default response echoes the submitted value (``input``), which
    could reflect passwords back to the client and into logs.
    """
    return [
        {"loc": list(e.get("loc", ())), "msg": redact(str(e.get("msg", ""))), "type": e.get("type", "")}
        for e in errors
    ]


async def app_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Handle :class:`AppException` subclasses."""
    assert isinstance(exc, AppException)
    return error_response(
        request,
        status_code=exc.status_code,
        message=exc.message,
        error_code=exc.error_code,
        details=exc.details,
        headers=exc.headers,
    )


async def validation_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Handle request validation errors, preserving field-level details."""
    assert isinstance(exc, RequestValidationError)
    errors = _sanitize_validation_errors(exc.errors())
    return error_response(
        request,
        status_code=422,
        message="Validation failed.",
        error_code="VALIDATION_ERROR",
        details=errors,
        legacy_detail=errors,
    )


async def http_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Normalize FastAPI/Starlette ``HTTPException`` (used by existing controllers).

    * 4xx string details are the caller's intended client message and are kept
      (after redaction), so the legacy ``detail`` text is unchanged.
    * 5xx details are never echoed: they may carry internal information, so
      clients get a generic message (use :class:`DatabaseException` etc. for
      safe, intentional 5xx messages) and the original is logged.
    * Non-string details (dict/list/objects) are sanitized into JSON-safe
      ``details``; ``detail`` keeps that sanitized value for compatibility.
    """
    assert isinstance(exc, StarletteHTTPException)
    status_code = exc.status_code
    phrase = _status_phrase(status_code)
    code = _STATUS_ERROR_CODES.get(
        status_code, "INTERNAL_SERVER_ERROR" if status_code >= 500 else "HTTP_ERROR"
    )

    if status_code >= 500:
        logger.error(
            "HTTPException %s: %s",
            status_code,
            exc.detail,
            extra={"request_id": _request_id(request)},
        )
        return error_response(
            request,
            status_code=status_code,
            message=_GENERIC_5XX,
            error_code=code,
            headers=_safe_headers(exc.headers),
        )

    if isinstance(exc.detail, str):
        message, details, legacy = exc.detail, None, None
    else:
        message, details = phrase, exc.detail
        legacy = exc.detail
    return error_response(
        request,
        status_code=status_code,
        message=message,
        error_code=code,
        details=details,
        legacy_detail=legacy,
        headers=_safe_headers(exc.headers),
    )


def _status_phrase(status_code: int) -> str:
    try:
        return HTTPStatus(status_code).phrase
    except ValueError:
        return "HTTP error"


def _safe_headers(headers: dict[str, str] | None) -> dict[str, str] | None:
    """Drop header values containing CR/LF (response splitting)."""
    if not headers:
        return None
    return {k: v for k, v in headers.items() if "\r" not in v and "\n" not in v}


async def database_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Handle uncaught SQLAlchemy errors without leaking SQL or parameters."""
    logger.error(
        "Unhandled database error",
        exc_info=exc,
        extra={"request_id": _request_id(request)},
    )
    return error_response(
        request,
        status_code=500,
        message="An internal database error occurred.",
        error_code="DATABASE_ERROR",
    )


async def unexpected_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Catch-all: log with traceback, return a generic 500.

    Stack traces and exception messages are never put in the response. (With
    ``DEBUG=true`` Starlette's own debug page takes over before this handler
    runs; ``DEBUG`` is rejected by config validation in production.)
    """
    logger.error(
        "Unhandled exception on %s %s",
        request.method,
        request.url.path,
        exc_info=exc,
        extra={"request_id": _request_id(request)},
    )
    return error_response(
        request,
        status_code=500,
        message="Internal server error.",
        error_code="INTERNAL_SERVER_ERROR",
    )


def register_exception_handlers(app: FastAPI, *, database_errors: bool = True) -> None:
    """Register every global handler on ``app``.

    ``database_errors=False`` (an application without the database module) skips the
    SQLAlchemy handler so SQLAlchemy is not imported at all.
    """
    app.add_exception_handler(AppException, app_exception_handler)
    app.add_exception_handler(RequestValidationError, validation_exception_handler)
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)
    if database_errors:
        from sqlalchemy.exc import SQLAlchemyError  # lazy: only applications that have a database

        app.add_exception_handler(SQLAlchemyError, database_exception_handler)
    app.add_exception_handler(Exception, unexpected_exception_handler)
