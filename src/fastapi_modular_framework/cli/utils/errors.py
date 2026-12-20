"""Exceptions raised by CLI components and their exit codes."""

EXIT_OK = 0
EXIT_FAILURE = 1  # operation could not be completed (e.g. file exists)
EXIT_USAGE = 2  # invalid user input


class CLIError(Exception):
    """Base class for expected, user-facing CLI errors."""

    exit_code = EXIT_FAILURE


class InvalidNameError(CLIError):
    """The supplied component name is not acceptable."""

    exit_code = EXIT_USAGE


class UnsafePathError(CLIError):
    """A generated path would leave the project directory."""

    exit_code = EXIT_USAGE


class FileExistsCLIError(CLIError):
    """The target file already exists and --force was not given."""


class ProjectRootError(CLIError):
    """The command was not run inside a project."""


class TemplateError(CLIError):
    """A template is missing or references an unknown variable."""


class MigrationError(CLIError):
    """A migration operation failed (message is safe to print)."""


class MigrationUsageError(MigrationError):
    """An invalid option value or combination for a migration command (exit code 2, nothing was changed)."""

    exit_code = EXIT_USAGE


class DatabaseConnectionError(CLIError):
    """The database could not be reached (message is safe to print)."""


class ProjectGenerationError(CLIError):
    """A new project could not be generated (nothing was left behind)."""
