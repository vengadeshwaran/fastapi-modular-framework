"""make:job - generate a background job class."""

from fastapi_modular_framework.cli.commands.make_common import force_option, name_argument, run_make
from fastapi_modular_framework.cli.commands.spec import CommandSpec
from fastapi_modular_framework.cli.generators import JobGenerator


def make_job(
    name: str = name_argument(),
    force: bool = force_option(),
) -> None:
    """Generate app/jobs/send_welcome_email.py from a name like SendWelcomeEmail.

    Existing files are never overwritten unless --force is given. The job is
    not registered automatically (add it to QueueServiceProvider.JOBS).
    """
    run_make(JobGenerator, name, force)


SPEC = CommandSpec(
    name="make:job",
    callback=make_job,
    help="Create a new queue job class.",
)
