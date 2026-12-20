"""Command specification shared by command modules and the registry."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class CommandSpec:
    """Declares one CLI command.

    ``group`` (optional) nests the command under ``manage.py <group> <name>``.
    """

    name: str
    callback: Callable[..., Any]
    help: str
    group: str | None = None

    @property
    def display_name(self) -> str:
        """Name as the user types it."""
        return f"{self.group} {self.name}" if self.group else self.name
