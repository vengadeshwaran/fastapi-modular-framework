"""make:repository - generate a repository class/module."""

import typer

from fastapi_modular_framework.cli.commands.make_common import force_option, name_argument, run_make
from fastapi_modular_framework.cli.commands.spec import CommandSpec
from fastapi_modular_framework.cli.generators import RepositoryGenerator


def make_repository(
    name: str = name_argument(),
    force: bool = force_option(),
) -> None:
    """Generate app/repositories/product_repository.py from a name like ProductRepository.

    Existing files are never overwritten unless --force is given.
    """
    run_make(RepositoryGenerator, name, force)


SPEC = CommandSpec(
    name="make:repository",
    callback=make_repository,
    help="Create a new repository.",
)
