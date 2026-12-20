"""Shared runner for ``make:*`` commands (output format and exit codes)."""

from pathlib import Path

import typer

from fastapi_modular_framework.cli.generators.base import BaseGenerator
from fastapi_modular_framework.cli.utils import console
from fastapi_modular_framework.cli.utils.errors import CLIError
from fastapi_modular_framework.cli.utils.paths import find_project_layout



def name_argument() -> typer.models.ArgumentInfo:
    """Fresh ``name`` argument definition (not shared between commands)."""
    return typer.Argument(
        ...,
        metavar="NAME",
        help="Component name, e.g. Product or ProductService.",
    )


def force_option() -> typer.models.OptionInfo:
    """Fresh ``--force`` option definition."""
    return typer.Option(
        False, "--force", "-f", help="Overwrite the file if it already exists."
    )


def _generator(generator_class, root: Path | None):  # type: ignore[no-untyped-def]
    """Build a generator for ``root`` or, by default, the project found from the working directory."""
    if root is not None:
        return generator_class(root)
    layout = find_project_layout()
    return generator_class(layout.root, layout=layout)


def run_make(
    generator_class: type[BaseGenerator],
    name: str,
    force: bool,
    *,
    root: Path | None = None,
) -> None:
    """Run a generator, print the result and exit non-zero on failure."""
    try:
        generator = _generator(generator_class, root)
        result = generator.generate(name, force=force)
    except CLIError as exc:
        console.error(str(exc))
        raise typer.Exit(exc.exit_code) from exc

    verb = "overwritten" if result.write.overwritten else "created"
    console.success(f"{generator_class.label} {verb} successfully!")
    console.info()
    console.info("File:")
    console.info(result.write.relative_path.as_posix())
    for note in result.notes:
        console.info()
        console.info(f"Note: {note}")


def run_crud(name: str, force: bool, *, root: Path | None = None) -> None:
    """Generate a full CRUD module and print every created path."""
    from fastapi_modular_framework.cli.generators.crud import CrudGenerator  # local: keeps imports light

    try:
        generator = _generator(CrudGenerator, root)
        console.info(f"Creating CRUD module: {name}")
        console.info()
        result = generator.generate(name, force=force)
    except CLIError as exc:
        console.error(str(exc))
        raise typer.Exit(exc.exit_code) from exc

    for label, write in result.files:
        verb = "overwritten" if write.overwritten else "created"
        console.info(f"[OK] {label} {verb}")
        console.info(f"     {write.relative_path.as_posix()}")
    console.info()
    console.success("CRUD module generated successfully.")
    for note in result.notes:
        console.info()
        console.info(f"Note: {note}")
