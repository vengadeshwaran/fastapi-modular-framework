"""Errors raised by the testing utilities."""


class TestingError(Exception):
    """Base class for testing-utility errors (misuse of a helper, not a failing assertion)."""

    __test__ = False  # not a pytest test class


class UnsafeTestEnvironmentError(TestingError):
    """The configuration could touch production data or a real external service.

    Raised *before* anything is created, with a message that never contains URLs or credentials.
    """


class FakeAssertionError(AssertionError):
    """A fake's ``assert_*`` helper failed (an ordinary ``AssertionError`` for pytest)."""


class SimulatedFailure(TestingError):
    """The default exception a fake raises when you ask it to simulate a failure."""
