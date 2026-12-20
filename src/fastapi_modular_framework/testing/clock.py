"""A controllable clock, so TTL/expiry tests never sleep."""


class FakeClock:
    """Monotonic-style clock in seconds. Call it to read; ``advance()`` moves it forward."""

    def __init__(self, start: float = 1_000.0) -> None:
        self._now = float(start)

    def __call__(self) -> float:
        return self._now

    @property
    def now(self) -> float:
        return self._now

    def advance(self, seconds: float) -> float:
        if seconds < 0:
            raise ValueError("A clock can only move forward.")
        self._now += seconds
        return self._now
