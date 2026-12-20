"""Framework testing utilities.

Not imported by the application: ``fastapi_modular_framework.main``/``create_application`` never load this package, so production
processes do not pay for it and cannot be affected by it. Import it from tests (or ``conftest.py``)::

    from fastapi_modular_framework.testing import create_test_application, authenticated_client, FakeQueue
"""

from fastapi_modular_framework.testing.application import (
    TestingState,
    close_test_application,
    create_test_application,
    testing_application,
)
from fastapi_modular_framework.testing.assertions import (
    assert_error_envelope,
    assert_forbidden,
    assert_json_contains,
    assert_not_rate_limited,
    assert_rate_limited,
    assert_request_id_present,
    assert_response_status,
    assert_unauthorized,
    assert_validation_error,
)
from fastapi_modular_framework.testing.authentication import AuthHelper, TestTokens, authenticated_client, bearer, create_user
from fastapi_modular_framework.testing.clock import FakeClock
from fastapi_modular_framework.testing.cli import CLIResult, run_cli
from fastapi_modular_framework.testing.database import TestDatabase, check_migrations, create_test_engine, database_session
from fastapi_modular_framework.testing.dependencies import override_binding, override_dependencies, override_dependency
from fastapi_modular_framework.testing.exceptions import FakeAssertionError, TestingError, UnsafeTestEnvironmentError
from fastapi_modular_framework.testing.fakes import (
    FakeCache,
    FakeEventDispatcher,
    FakeNotificationManager,
    FakeQueue,
    FakeRateLimiter,
    FakeScheduler,
    FakeStorage,
    use_rate_limiter,
)
from fastapi_modular_framework.testing.http import HTTPTestClient
from fastapi_modular_framework.testing.providers import bindings_provider, replace_providers
from fastapi_modular_framework.testing.settings import TEST_JWT_SECRET, assert_safe_settings, make_test_settings

__all__ = [
    "TEST_JWT_SECRET", "AuthHelper", "CLIResult", "FakeAssertionError", "FakeCache", "FakeClock",
    "FakeEventDispatcher", "FakeNotificationManager", "FakeQueue", "FakeRateLimiter", "FakeScheduler",
    "FakeStorage", "HTTPTestClient", "TestDatabase", "TestTokens", "TestingError", "TestingState",
    "UnsafeTestEnvironmentError", "assert_error_envelope", "assert_forbidden", "assert_json_contains",
    "assert_not_rate_limited", "assert_rate_limited", "assert_request_id_present", "assert_response_status",
    "assert_safe_settings", "assert_unauthorized", "assert_validation_error", "authenticated_client", "bearer",
    "bindings_provider", "check_migrations", "close_test_application", "create_test_application", "create_test_engine",
    "create_user", "database_session", "make_test_settings", "override_binding", "override_dependencies",
    "override_dependency", "replace_providers", "run_cli", "testing_application", "use_rate_limiter",
]
