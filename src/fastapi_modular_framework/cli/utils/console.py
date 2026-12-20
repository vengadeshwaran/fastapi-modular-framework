"""Consistent terminal output."""

import typer


def success(message: str) -> None:
    """Print a success line."""
    typer.secho(f"✔ {message}", fg=typer.colors.GREEN)


def warning(message: str) -> None:
    """Print a warning to stderr."""
    typer.secho(f"⚠ {message}", fg=typer.colors.YELLOW, err=True)


def error(message: str) -> None:
    """Print an error to stderr."""
    typer.secho(f"✖ {message}", fg=typer.colors.RED, err=True)


def info(message: str = "") -> None:
    """Print a plain line."""
    typer.echo(message)
