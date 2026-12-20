"""make:controller - generate a controller class/module."""

import typer

from fastapi_modular_framework.cli.commands.make_common import force_option, name_argument, run_make
from fastapi_modular_framework.cli.commands.spec import CommandSpec
from fastapi_modular_framework.cli.generators import ControllerGenerator


def make_controller(
    name: str = name_argument(),
    force: bool = force_option(),
) -> None:
    """Generate app/controllers/product_controller.py from a name like ProductController.

    Existing files are never overwritten unless --force is given.
    """
    run_make(ControllerGenerator, name, force)


SPEC = CommandSpec(
    name="make:controller",
    callback=make_controller,
    help="Create a new controller.",
)
