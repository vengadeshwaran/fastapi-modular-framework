"""make:middleware - generate a middleware class."""

from fastapi_modular_framework.cli.commands.make_common import force_option, name_argument, run_make
from fastapi_modular_framework.cli.commands.spec import CommandSpec
from fastapi_modular_framework.cli.generators import MiddlewareGenerator


def make_middleware(
    name: str = name_argument(),
    force: bool = force_option(),
) -> None:
    """Generate app/middleware/request_logger.py from a name like RequestLogger.

    Existing files are never overwritten unless --force is given. The result
    is not registered automatically.
    """
    run_make(MiddlewareGenerator, name, force)


SPEC = CommandSpec(
    name="make:middleware",
    callback=make_middleware,
    help="Create a new middleware class.",
)
