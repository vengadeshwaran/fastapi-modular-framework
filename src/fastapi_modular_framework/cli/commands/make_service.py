"""make:service - generate a service class/module."""

import typer

from fastapi_modular_framework.cli.commands.make_common import force_option, name_argument, run_make
from fastapi_modular_framework.cli.commands.spec import CommandSpec
from fastapi_modular_framework.cli.generators import ServiceGenerator


def make_service(
    name: str = name_argument(),
    force: bool = force_option(),
) -> None:
    """Generate app/services/product_service.py from a name like ProductService.

    Existing files are never overwritten unless --force is given.
    """
    run_make(ServiceGenerator, name, force)


SPEC = CommandSpec(
    name="make:service",
    callback=make_service,
    help="Create a new service.",
)
