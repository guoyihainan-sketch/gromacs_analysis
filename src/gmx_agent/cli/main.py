"""Typer entry point for the `gmxa` console script."""

from __future__ import annotations

import uuid
from importlib import metadata as importlib_metadata

import typer

import gmx_agent.skills  # noqa: F401  -- import side effect: registers built-in skills
from gmx_agent.cli.run import register_skill_commands, run_app
from gmx_agent.cli.state import AppState
from gmx_agent.config.settings import Settings
from gmx_agent.core.logging_setup import configure_logging, set_trace_id

PACKAGE_NAME = "gmx-agent"

app = typer.Typer(no_args_is_help=True, add_completion=False)

register_skill_commands()
app.add_typer(run_app, name="run")


def _version_callback(show_version: bool) -> None:
    if show_version:
        typer.echo(importlib_metadata.version(PACKAGE_NAME))
        raise typer.Exit()


@app.callback()
def main(
    ctx: typer.Context,
    version: bool = typer.Option(
        False,
        "--version",
        callback=_version_callback,
        is_eager=True,
        help="Show the gmx-agent version and exit.",
    ),
    verbose: bool = typer.Option(
        False,
        "--verbose",
        help="On error, print the full traceback instead of a one-line summary.",
    ),
) -> None:
    """gmx-agent: CLI-first GROMACS trajectory analysis agent."""
    settings = Settings()
    trace_id = uuid.uuid4().hex[:12]
    set_trace_id(trace_id)
    configure_logging(settings)
    ctx.obj = AppState(settings=settings, trace_id=trace_id, verbose=verbose)


def _not_implemented(command: str) -> None:
    typer.echo(f"'{command}' is not implemented yet.", err=True)
    raise typer.Exit(code=1)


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
