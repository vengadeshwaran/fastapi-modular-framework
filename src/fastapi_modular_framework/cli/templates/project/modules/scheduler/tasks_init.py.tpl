"""Define this project's scheduled tasks in ``register``; the project's scheduler provider calls it once at boot
with the framework's ``Scheduler``::

    from fastapi_modular_framework.scheduler.scheduler import Scheduler


    def register(scheduler: Scheduler) -> None:
        @scheduler.daily_at("09:00", name="daily-digest", prevent_overlap=True)
        def daily_digest() -> None:
            ...

        scheduler.task(name="cleanup", schedule="0 3 * * *", queue=True)(cleanup)   # runs in a queue worker

Task names are lowercase letters, digits and ``. _ : -``. Handlers may be sync or ``async``.
"""

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # the scheduler package is only imported when the scheduler runs
    from fastapi_modular_framework.scheduler.scheduler import Scheduler


def register(scheduler: "Scheduler") -> None:
    """Add this project's tasks to ``scheduler`` (none yet)."""
