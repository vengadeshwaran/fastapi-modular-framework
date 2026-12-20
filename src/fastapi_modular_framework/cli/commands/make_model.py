"""make:model - generate a model class/module."""

import typer

from fastapi_modular_framework.cli.commands.make_common import force_option, name_argument, run_make
from fastapi_modular_framework.cli.commands.spec import CommandSpec
from fastapi_modular_framework.cli.generators import ModelGenerator


def make_model(
    name: str = name_argument(),
    force: bool = force_option(),
) -> None:
    """Generate app/models/product.py from a name like Product.

    Existing files are never overwritten unless --force is given.
    """
    run_make(ModelGenerator, name, force)


SPEC = CommandSpec(
    name="make:model",
    callback=make_model,
    help="Create a new model.",
)
