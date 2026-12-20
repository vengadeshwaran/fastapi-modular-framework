"""Central command registry.

Commands are declared as metadata in the module manifest
(``framework/modules/manifest.py``: ``core`` owns the CLI foundation and the
generators, every other module owns its runtime commands) and are imported
**lazily, only for the modules that are loaded** for the current configuration.
In legacy mode (``FRAMEWORK_MODULES`` unset) every module is loaded, so
``manage.py --help`` is unchanged; in explicit mode disabled modules' command
modules are never imported.

To add a command: create ``cli/commands/<name>.py`` exposing a ``SPEC``, add
its dotted path to the owning module in the manifest and, to control where it
appears in ``--help``, to ``COMMAND_ORDER`` below.
"""

from collections.abc import Iterable
from typing import Any

import typer

from fastapi_modular_framework.cli.commands.spec import CommandSpec
from fastapi_modular_framework.framework.modules import (
    MANIFEST,
    ModuleError,
    ModuleLoadError,
    ModuleRegistry,
    import_from_path,
    resolve_activation,
)

#: Display/registration order (the historical order of ``COMMANDS``).
COMMAND_ORDER: tuple[str, ...] = (
    "fastapi_modular_framework.cli.commands.general:LIST_SPEC",
    "fastapi_modular_framework.cli.commands.general:VERSION_SPEC",
    "fastapi_modular_framework.cli.commands.make_controller:SPEC",
    "fastapi_modular_framework.cli.commands.make_model:SPEC",
    "fastapi_modular_framework.cli.commands.make_service:SPEC",
    "fastapi_modular_framework.cli.commands.make_repository:SPEC",
    "fastapi_modular_framework.cli.commands.make_migration:SPEC",
    "fastapi_modular_framework.cli.commands.migrate:SPEC",
    "fastapi_modular_framework.cli.commands.migration_status:SPEC",
    "fastapi_modular_framework.cli.commands.migration_history:SPEC",
    "fastapi_modular_framework.cli.commands.rollback:SPEC",
    "fastapi_modular_framework.cli.commands.migrate_reset:SPEC",
    "fastapi_modular_framework.cli.commands.migrate_check:SPEC",
    "fastapi_modular_framework.cli.commands.database_check:SPEC",
    "fastapi_modular_framework.cli.commands.make_menu:SPEC",
    "fastapi_modular_framework.cli.commands.make_crud:SPEC",
    "fastapi_modular_framework.cli.commands.make_resource:SPEC",
    "fastapi_modular_framework.cli.commands.make_middleware:SPEC",
    "fastapi_modular_framework.cli.commands.make_provider:SPEC",
    "fastapi_modular_framework.cli.commands.make_command:SPEC",
    "fastapi_modular_framework.cli.commands.health:SPEC",
    "fastapi_modular_framework.cli.commands.check:SPEC",
    "fastapi_modular_framework.cli.commands.create_project:SPEC",
    "fastapi_modular_framework.cli.commands.cache_check:SPEC",
    "fastapi_modular_framework.cli.commands.make_event:SPEC",
    "fastapi_modular_framework.cli.commands.make_listener:SPEC",
    "fastapi_modular_framework.cli.commands.event_list:SPEC",
    "fastapi_modular_framework.cli.commands.make_job:SPEC",
    "fastapi_modular_framework.cli.commands.queue_work:SPEC",
    "fastapi_modular_framework.cli.commands.queue_admin:FAILED_SPEC",
    "fastapi_modular_framework.cli.commands.queue_admin:RETRY_SPEC",
    "fastapi_modular_framework.cli.commands.queue_admin:FORGET_SPEC",
    "fastapi_modular_framework.cli.commands.queue_admin:FLUSH_SPEC",
    "fastapi_modular_framework.cli.commands.queue_admin:CHECK_SPEC",
    "fastapi_modular_framework.cli.commands.schedule_admin:LIST_SPEC",
    "fastapi_modular_framework.cli.commands.schedule_work:RUN_SPEC",
    "fastapi_modular_framework.cli.commands.schedule_work:WORK_SPEC",
    "fastapi_modular_framework.cli.commands.schedule_admin:CHECK_SPEC",
    "fastapi_modular_framework.cli.commands.schedule_admin:HISTORY_SPEC",
    "fastapi_modular_framework.cli.commands.schedule_admin:CLEAR_SPEC",
    "fastapi_modular_framework.cli.commands.make_notification:SPEC",
    "fastapi_modular_framework.cli.commands.notification_admin:CHECK_SPEC",
    "fastapi_modular_framework.cli.commands.notification_admin:CHANNELS_SPEC",
    "fastapi_modular_framework.cli.commands.storage_admin:CHECK_SPEC",
    "fastapi_modular_framework.cli.commands.storage_admin:LINKS_SPEC",
    "fastapi_modular_framework.cli.commands.rate_limit_check:SPEC",
)


#: Import names of the packages the framework's optional extras install. Only their absence is tolerated.
OPTIONAL_IMPORTS = frozenset(
    {"sqlalchemy", "alembic", "psycopg", "jwt", "argon2", "email_validator", "cronsim", "redis", "boto3", "jinja2", "firebase_admin"}
)


def _is_missing_distribution(exc: ModuleLoadError) -> bool:
    """True when the load failed because a package of an optional extra is not installed (and nothing else)."""
    cause = exc.__cause__
    return isinstance(cause, ModuleNotFoundError) and (cause.name or "").partition(".")[0] in OPTIONAL_IMPORTS


def _specs_for(registry: ModuleRegistry, loaded: Iterable[str], *, skip_unavailable: bool = False) -> tuple[CommandSpec, ...]:
    """Import and order the command specs of ``loaded`` modules (and nothing else).

    ``skip_unavailable`` (legacy mode: nothing was configured explicitly) leaves out the commands of a module whose
    optional packages are not installed, so a core-only installation lists and runs the commands it can run. In
    explicit mode a missing package is a configuration error and is raised.
    """
    paths = [(name, path) for name in loaded for path in registry.get(name).commands]
    rank = {path: i for i, path in enumerate(COMMAND_ORDER)}
    paths.sort(key=lambda item: rank.get(item[1], len(rank)))  # stable: unknown paths keep manifest order
    specs: list[CommandSpec] = []
    for name, path in paths:
        try:
            specs.append(import_from_path(path, name))
        except ModuleLoadError as exc:
            if not (skip_unavailable and _is_missing_distribution(exc)):
                raise
    return tuple(specs)


def get_command_specs(settings: Any = None) -> tuple[CommandSpec, ...]:
    """Specs for the modules loaded under ``settings`` (default: the process settings).

    If the settings cannot be loaded at all (broken environment) every command is
    returned, exactly as before modules existed, so the CLI never becomes unusable.
    A *module configuration* error is not swallowed: it is raised with its message.
    """
    registry = ModuleRegistry(MANIFEST)
    if settings is None:
        try:
            from fastapi_modular_framework.core.config import get_settings

            settings = get_settings()
        except ModuleError:  # a module configuration error (e.g. a selected driver's package is missing): say so
            raise
        except Exception:  # noqa: BLE001 - invalid environment: fall back to the full command set
            names = registry.resolve([s.name for s in registry.list_modules() if not s.development_only])
            return _specs_for(registry, names, skip_unavailable=True)
    plan = resolve_activation(settings, registry)
    return _specs_for(registry, plan.loaded, skip_unavailable=not plan.explicit)


def __getattr__(name: str) -> Any:
    """``COMMANDS`` (every runtime command) stays available for compatibility, built on access."""
    if name == "COMMANDS":
        registry = ModuleRegistry(MANIFEST)
        return _specs_for(registry, registry.resolve([s.name for s in registry.list_modules() if not s.development_only]))
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def register_commands(
    app: typer.Typer,
    specs: tuple[CommandSpec, ...] | None = None,
) -> None:
    """Attach ``specs`` (default: those of the current configuration) to ``app``; duplicate names are rejected."""
    seen: set[str] = set()
    groups: dict[str, typer.Typer] = {}
    for spec in specs if specs is not None else get_command_specs():
        if spec.display_name in seen:
            raise ValueError(f"Duplicate CLI command: {spec.display_name}")
        seen.add(spec.display_name)

        target = app
        if spec.group:
            if spec.group not in groups:
                groups[spec.group] = typer.Typer(
                    help=f"{spec.group} commands.",
                    no_args_is_help=True,
                    rich_markup_mode=None,
                )
                app.add_typer(groups[spec.group], name=spec.group)
            target = groups[spec.group]
        target.command(name=spec.name, help=spec.help)(spec.callback)
