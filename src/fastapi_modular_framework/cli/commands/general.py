"""General commands: ``list`` and ``version``."""

from fastapi_modular_framework.cli import __version__
from fastapi_modular_framework.cli.commands.spec import CommandSpec
from fastapi_modular_framework.cli.utils import console


def list_commands() -> None:
    """Show every available command."""
    # Imported lazily: the registry imports this module.
    from fastapi_modular_framework.cli.registry import get_command_specs

    specs = sorted(get_command_specs(), key=lambda s: s.display_name)
    width = max(len(s.display_name) for s in specs)
    console.info("Available commands:")
    for spec in specs:
        console.info(f"  {spec.display_name.ljust(width)}  {spec.help}")


def show_version() -> None:
    """Show the CLI and application versions."""
    console.info(f"Framework CLI {__version__}")
    try:  # settings need a valid environment; never let that break `version`
        from fastapi_modular_framework.core.config import get_settings

        settings = get_settings()
        console.info(f"Application {settings.APP_NAME} {settings.APP_VERSION} (application version, not the framework version)")
    except Exception:  # noqa: BLE001
        console.info("Application version unavailable (check your environment).")


LIST_SPEC = CommandSpec("list", list_commands, "List all available commands.")
VERSION_SPEC = CommandSpec("version", show_version, "Show CLI and application versions.")
