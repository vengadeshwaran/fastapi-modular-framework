"""storage:check and storage:links (secrets and absolute paths are never printed)."""

import os
from pathlib import Path

import typer

from fastapi_modular_framework.cli.commands.runner import ask_confirmation, exit_on_error
from fastapi_modular_framework.cli.commands.spec import CommandSpec
from fastapi_modular_framework.cli.services.storage import open_runtime
from fastapi_modular_framework.cli.utils import console
from fastapi_modular_framework.cli.utils.errors import EXIT_FAILURE, EXIT_USAGE
from fastapi_modular_framework.core.config import get_settings


def storage_check(
    connect: bool = typer.Option(False, "--connect", help="Also contact remote disks (e.g. S3 head_bucket). Sends no data."),
) -> None:
    """Check storage configuration, the default disk, directory permissions and driver availability."""
    settings = get_settings()
    console.info("Storage Check")
    console.info()
    console.info(f"Enabled: {'yes' if settings.STORAGE_ENABLED else 'no'}")
    console.info(f"Default disk: {settings.STORAGE_DEFAULT_DISK}")
    console.info(f"Max file size: {settings.STORAGE_MAX_FILE_SIZE} bytes")
    console.info(f"Allowed extensions: {', '.join(settings.storage_allowed_extensions) or 'any (executables blocked)'}")
    console.info(f"Allowed MIME types: {', '.join(settings.storage_allowed_mime_types) or 'any'}")
    if settings.STORAGE_S3_BUCKET:
        console.info(
            f"S3: bucket={settings.STORAGE_S3_BUCKET} region={settings.STORAGE_S3_REGION or 'default'} "
            f"endpoint={'custom' if settings.STORAGE_S3_ENDPOINT else 'aws'} "
            f"credentials={'configured' if settings.STORAGE_S3_ACCESS_KEY.get_secret_value() else 'default chain'}"
        )
    if not settings.STORAGE_ENABLED:
        console.info()
        console.info("Storage is disabled; nothing else to check.")
        return
    problems = 0
    with exit_on_error(), open_runtime(settings) as rt:
        for disk, ok, message in rt.manager.check(connect=connect):
            if ok:
                console.info(f"Disk {disk}: OK")
            else:
                problems += 1
                console.error(f"Disk {disk}: Failed ({message})")
    console.info()
    if problems:
        console.error(f"{problems} problem(s) found.")
        raise typer.Exit(EXIT_FAILURE)
    console.success("All checks passed.")


def _link_state(link: Path, target: Path) -> str:
    if link.is_symlink():
        return "ok" if link.resolve() == target.resolve() else "wrong"
    return "blocked" if link.exists() else "missing"


def storage_links(
    create: bool = typer.Option(False, "--create", help="Create the public link if it is missing."),
    force: bool = typer.Option(False, "--force", help="With --create: replace a link that points elsewhere (symlinks only)."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Do not ask for confirmation."),
) -> None:
    """Inspect (or with --create, create) the public/storage -> storage/app/public link."""
    from fastapi_modular_framework.storage.factory import project_relative, project_root, resolve_root

    settings = get_settings()
    if not settings.STORAGE_ENABLED:
        console.error("Storage is disabled. Set STORAGE_ENABLED=true to manage storage links.")
        raise typer.Exit(EXIT_FAILURE)
    if force and not create:
        console.error("--force only makes sense together with --create.")
        raise typer.Exit(EXIT_USAGE)
    link = resolve_root(settings.STORAGE_PUBLIC_LINK)
    target = resolve_root(settings.STORAGE_PUBLIC_ROOT)
    link_name, target_name = project_relative(link), project_relative(target)
    # the link itself must live inside the project, and must not be the target (or inside it)
    parent_real = Path(os.path.realpath(link.parent))
    root = project_root()
    if not (parent_real == root or root in parent_real.parents) or os.path.abspath(link) == os.path.abspath(target):
        console.error("STORAGE_PUBLIC_LINK must be a path inside the project, different from STORAGE_PUBLIC_ROOT.")
        raise typer.Exit(EXIT_FAILURE)

    state = _link_state(link, target)
    messages = {
        "ok": f"Link OK: {link_name} -> {target_name}",
        "missing": f"Link missing: {link_name} (run with --create)",
        "wrong": f"Link {link_name} points somewhere else (use --create --force to replace the link)",
        "blocked": f"{link_name} exists and is not a symlink; it will never be replaced automatically.",
    }
    (console.info if state in ("ok", "missing") else console.warning)(messages[state])
    if state == "ok" or not create:
        raise typer.Exit(0 if state in ("ok", "missing") else EXIT_FAILURE)
    if state == "blocked":
        raise typer.Exit(EXIT_FAILURE)
    if state == "wrong" and not force:
        console.error("Refusing to replace an existing link without --force.")
        raise typer.Exit(EXIT_FAILURE)
    action = "Replace" if state == "wrong" else "Create"
    if not yes and not ask_confirmation(f"{action} the link {link_name} -> {target_name}?"):
        console.info("Cancelled.")
        raise typer.Exit(EXIT_FAILURE)
    try:
        target.mkdir(parents=True, exist_ok=True)
        link.parent.mkdir(parents=True, exist_ok=True)
        if state == "wrong":
            link.unlink()  # a symlink only: never a real file or directory
        link.symlink_to(target, target_is_directory=True)
    except OSError:
        console.error("The link could not be created (check permissions).")
        raise typer.Exit(EXIT_FAILURE) from None
    console.success(f"Link created: {link_name} -> {target_name}")


CHECK_SPEC = CommandSpec(name="storage:check", callback=storage_check, help="Check storage configuration and disks.")
LINKS_SPEC = CommandSpec(name="storage:links", callback=storage_links, help="Inspect or create the public storage link.")
