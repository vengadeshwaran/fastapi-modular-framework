"""make:resource - generate the Pydantic schemas for a resource."""

from fastapi_modular_framework.cli.commands.make_common import force_option, name_argument, run_make
from fastapi_modular_framework.cli.commands.spec import CommandSpec
from fastapi_modular_framework.cli.generators import ResourceGenerator


def make_resource(
    name: str = name_argument(),
    force: bool = force_option(),
) -> None:
    """Generate app/schemas/product.py from a name like Product.

    Existing files are never overwritten unless --force is given. The result
    is not registered automatically.
    """
    run_make(ResourceGenerator, name, force)


SPEC = CommandSpec(
    name="make:resource",
    callback=make_resource,
    help="Create the Pydantic schemas for a resource.",
)
