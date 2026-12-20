"""Shared option parsing and confirmation policy of the migration commands (STEP 9 Phase 3.4).

Every migration command takes its scope through :func:`parse_scope`, so usage errors (exit code 2) are identical everywhere.
The confirmation policy of ``rollback`` (:func:`confirm_rollback`) is a pure function so that it can be tested without a terminal.
"""

from __future__ import annotations

from collections.abc import Callable

from fastapi_modular_framework.cli.utils.errors import MigrationError, MigrationUsageError  # noqa: F401 - re-exported

ALL_SCOPES = ("all", "framework", "project")
ROLLBACK_SCOPES = ("framework", "project")


def parse_scope(value: str, *, allowed: tuple[str, ...] = ALL_SCOPES) -> str:
    """The validated scope name; anything else is a usage error that changes nothing."""
    if value in allowed:
        return value
    if value == "all" and "all" not in allowed:
        raise MigrationUsageError("This command works on one scope at a time: choose 'framework' or 'project'.")
    choices = ", ".join(f"'{name}'" for name in allowed)
    raise MigrationUsageError(f"Unknown migration scope: choose one of {choices}.")


def require_project_scope(configured: bool) -> None:
    if not configured:
        raise MigrationUsageError(
            "This project has no project migrations configured: add [tool.fastapi-modular.migrations] enabled = true to pyproject.toml "
            "(or run 'make:migration' once) before using --scope project."
        )


def default_scope(configured: bool) -> str:
    """Destructive commands act on the project scope when it exists (AD-5), else on the framework scope."""
    return "project" if configured else "framework"


def confirm_rollback(
    *,
    production: bool,
    scope: str,
    target: str,
    yes: bool,
    confirm_revision: str | None,
    ask_yes: Callable[[], bool],
    ask_typed: Callable[[str], str],
) -> bool:
    """Whether the rollback may proceed. Raises :class:`MigrationError` for a refusal that must be reported (exit 1).

    * a ``--confirm-revision`` that is given must equal the target (also outside production, never silently ignored);
    * production, project scope: the target must be confirmed (``--confirm-revision`` or typed); ``--yes`` alone fails;
    * otherwise the ordinary yes/no prompt or ``--yes``.
    Framework rollback in production never reaches this function (it is blocked earlier).
    """
    if confirm_revision is not None and confirm_revision != target:
        raise MigrationError(f"--confirm-revision '{confirm_revision}' does not match the rollback target '{target}'. Nothing was changed.")
    if production and scope == "project":
        if confirm_revision == target:
            return True if yes else ask_yes()
        if yes:
            raise MigrationError(
                "In production a project rollback must confirm its target revision: pass --yes --confirm-revision "
                f"{target} (or type the target interactively). Nothing was changed."
            )
        return ask_typed(target).strip() == target
    return True if yes else ask_yes()
