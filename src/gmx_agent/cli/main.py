"""Typer entry point for the `gmxa` console script."""

from __future__ import annotations

import uuid

import typer

import gmx_agent.skills  # noqa: F401  -- import side effect: registers built-in skills
from gmx_agent.cli.config import config_app
from gmx_agent.cli.errors import report_and_exit
from gmx_agent.cli.run import register_skill_commands, run_app
from gmx_agent.cli.state import AppState
from gmx_agent.config.settings import load_settings
from gmx_agent.core.logging_setup import configure_logging, set_trace_id
from gmx_agent.core.version import tool_version
from gmx_agent.llm.availability import LLM_UNAVAILABLE_HINT, is_llm_available

app = typer.Typer(no_args_is_help=True, add_completion=False)

register_skill_commands()
app.add_typer(run_app, name="run")
app.add_typer(config_app, name="config", help="Inspect gmx-agent configuration.")


def _version_callback(show_version: bool) -> None:
    if show_version:
        typer.echo(tool_version())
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
    # Generate the trace id first so a failing load_settings() still has one
    # to report. Everything below can fail -- load_settings() on a bad env
    # var (translated to a one-line UserInputError there, not pydantic's raw
    # ValidationError dump), configure_logging() on an unwritable log
    # directory -- and none of it may be reported via the logger, since the
    # logger may not exist yet or may be exactly what is broken.
    # report_and_exit() below is called with no logger for that reason.
    trace_id = uuid.uuid4().hex[:12]
    set_trace_id(trace_id)
    try:
        settings = load_settings()
        configure_logging(settings)
    except Exception as exc:
        report_and_exit(exc, trace_id=trace_id, verbose=verbose)
        return
    ctx.obj = AppState(settings=settings, trace_id=trace_id, verbose=verbose)


def _not_implemented(command: str) -> None:
    typer.echo(f"'{command}' is not implemented yet.", err=True)
    raise typer.Exit(code=1)


@app.command()
def plan() -> None:
    """Plan an analysis run without executing it (not implemented yet)."""
    _not_implemented("plan")


@app.command()
def chat(ctx: typer.Context) -> None:
    """Start an interactive analysis session (not implemented yet)."""
    state: AppState = ctx.obj
    if not is_llm_available(state.settings):
        typer.echo(LLM_UNAVAILABLE_HINT)
        raise typer.Exit(code=0)
    _not_implemented("chat")


@app.command()
def skills() -> None:
    """List available analysis skills (not implemented yet)."""
    _not_implemented("skills")


@app.command()
def benchmark() -> None:
    """Benchmark backend performance (not implemented yet)."""
    _not_implemented("benchmark")
