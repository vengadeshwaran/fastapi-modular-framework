"""make:provider - generate a service provider."""

from fastapi_modular_framework.cli.commands.make_common import force_option, name_argument, run_make
from fastapi_modular_framework.cli.commands.spec import CommandSpec
from fastapi_modular_framework.cli.generators import ProviderGenerator


def make_provider(
    name: str = name_argument(),
    force: bool = force_option(),
) -> None:
    """Generate app/providers/payment.py from a name like PaymentProvider.

    Existing files are never overwritten unless --force is given. The result
    is not registered automatically.
    """
    run_make(ProviderGenerator, name, force)


SPEC = CommandSpec(
    name="make:provider",
    callback=make_provider,
    help="Create a new service provider.",
)
