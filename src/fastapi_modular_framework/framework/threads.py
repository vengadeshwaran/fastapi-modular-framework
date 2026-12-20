"""Run blocking callables without blocking the event loop (shared by queue worker and scheduler)."""

import asyncio
from collections.abc import Callable
import contextvars
import threading
from typing import Any


async def run_in_daemon_thread(fn: Callable[[], Any]) -> Any:
    """Run ``fn`` in a daemon thread; awaiting can be cancelled, the thread cannot."""
    loop = asyncio.get_running_loop()
    future: asyncio.Future[Any] = loop.create_future()
    context = contextvars.copy_context()

    def settle(result: Any, error: BaseException | None) -> None:
        if future.cancelled():
            return
        if error is not None:
            future.set_exception(error)
        else:
            future.set_result(result)

    def target() -> None:
        try:
            result = context.run(fn)
        except BaseException as exc:  # noqa: BLE001 - forwarded to the awaiting side
            outcome: tuple[Any, BaseException | None] = (None, exc)
        else:
            outcome = (result, None)
        try:
            loop.call_soon_threadsafe(settle, *outcome)
        except RuntimeError:
            pass  # the loop already closed (a timed-out job finished after the worker stopped)

    threading.Thread(target=target, name="queue-job", daemon=True).start()
    return await future
