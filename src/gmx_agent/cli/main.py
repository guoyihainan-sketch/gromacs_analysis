"""Typer entry point for the `gmxa` console script."""

from importlib import metadata as importlib_metadata

import typer

PACKAGE_NAME = "gmx-agent"

app = typer.Typer(no_args_is_help=True, add_completion=False)


def _version_callback(show_version: bool) -> None:
    if show_version:
        typer.echo(importlib_metadata.version(PACKAGE_NAME))
        raise typer.Exit()


@app.callback()
def main(
    version: bool = typer.Option(
        False,
        "--version",
        callback=_version_callback,
        is_eager=True,
        help="Show the gmx-agent version and exit.",
    ),
) -> None:
    """gmx-agent: CLI-first GROMACS trajectory analysis agent."""


def _not_implemented(command: str) -> None:
    typer.echo(f"'{command}' is not implemented yet.", err=True)
    raise typer.Exit(code=1)


@app.command()
def run() -> None:
    """Run an analysis skill against a trajectory (not implemented yet)."""
    _not_implemented("run")


@app.command()
def plan() -> None:
    """Plan an analysis run without executing it (not implemented yet)."""
    _not_implemented("plan")


@app.command()
def chat() -> None:
    """Start an interactive analysis session (not implemented yet)."""
    _not_implemented("chat")


@app.command()
def skills() -> None:
    """List available analysis skills (not implemented yet)."""
    _not_implemented("skills")


@app.command()
def benchmark() -> None:
    """Benchmark backend performance (not implemented yet)."""
    _not_implemented("benchmark")


@app.command()
def config() -> None:
    """Inspect or edit gmx-agent configuration (not implemented yet)."""
    _not_implemented("config")
