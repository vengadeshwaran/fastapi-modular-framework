"""Base application exceptions carrying an HTTP status and a stable error code."""

from typing import Any


class AppException(Exception):
    """Base class for errors that map to a standard API error response."""

    status_code: int = 500
    error_code: str = "APPLICATION_ERROR"
    default_message: str = "An application error occurred."

    def __init__(
        self,
        message: str | None = None,
        *,
        details: Any = None,
        error_code: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.message = message or self.default_message
        self.details = details
        self.headers = headers
        if error_code is not None:
            self.error_code = error_code
        super().__init__(self.message)


class ValidationException(AppException):
    """Business-rule or input validation failure."""

    status_code = 422
    error_code = "VALIDATION_ERROR"
    default_message = "Validation failed."


class AuthenticationException(AppException):
    """Missing or invalid credentials."""

    status_code = 401
    error_code = "AUTHENTICATION_FAILED"
    default_message = "Authentication failed."

    def __init__(self, message: str | None = None, **kwargs: Any) -> None:
        kwargs.setdefault("headers", {"WWW-Authenticate": "Bearer"})
        super().__init__(message, **kwargs)


class AuthorizationException(AppException):
    """Authenticated but not permitted."""

    status_code = 403
    error_code = "FORBIDDEN"
    default_message = "You do not have permission to perform this action."


class ResourceNotFoundException(AppException):
    """The requested resource does not exist."""

    status_code = 404
    error_code = "RESOURCE_NOT_FOUND"
    default_message = "Resource not found."


class ConflictException(AppException):
    """The request conflicts with current state (e.g. duplicate)."""

    status_code = 409
    error_code = "CONFLICT"
    default_message = "The request conflicts with the current state."


class DatabaseException(AppException):
    """A database operation failed. Message is always safe to expose."""

    status_code = 500
    error_code = "DATABASE_ERROR"
    default_message = "An internal database error occurred."
