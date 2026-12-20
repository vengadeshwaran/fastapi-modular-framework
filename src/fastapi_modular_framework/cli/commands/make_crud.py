"""make:crud - generate a complete CRUD module."""

import typer

from fastapi_modular_framework.cli.commands.make_common import force_option, name_argument, run_crud
from fastapi_modular_framework.cli.commands.spec import CommandSpec


def make_crud(
    name: str = name_argument(),
    force: bool = force_option(),
) -> None:
    """Generate model, schemas, repository, service, controller and API route.

    All six targets are checked first: if any exists (and --force is not
    given) nothing is written. Routes are not registered automatically.
    """
    run_crud(name, force)


SPEC = CommandSpec(
    name="make:crud",
    callback=make_crud,
    help="Create a complete CRUD module.",
)
