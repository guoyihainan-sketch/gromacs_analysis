"""Typer entry point for the `gmxa` console script."""

from __future__ import annotations

import uuid
import warnings
from typing import Annotated

import typer

import gmx_agent.skills  # noqa: F401  -- import side effect: registers built-in skills
from gmx_agent.cli.benchmark import benchmark_command
from gmx_agent.cli.chat import chat_command
from gmx_agent.cli.config import config_app, parse_set_options
from gmx_agent.cli.doctor import doctor_command
from gmx_agent.cli.errors import report_and_exit
from gmx_agent.cli.plan import plan_command
from gmx_agent.cli.run_commands import register_skill_commands, run_app
from gmx_agent.cli.skills import skills_app
from gmx_agent.cli.state import AppState
from gmx_agent.config.settings import load_settings
from gmx_agent.core.logging_setup import configure_logging, set_trace_id
from gmx_agent.core.version import tool_version

# MDAnalysis DCDReader emits a 3.0-migration DeprecationWarning on first
# trajectory open; keep it off CLI stderr without hiding other deprecations.
warnings.filterwarnings("ignore", category=DeprecationWarning, module="MDAnalysis.*")

app = typer.Typer(no_args_is_help=True, add_completion=False)

register_skill_commands()
app.add_typer(run_app, name="run")
app.add_typer(skills_app, name="skills")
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
    set_values: Annotated[
        list[str] | None,
        typer.Option(
            "--set",
            help="Override a setting for this invocation as KEY=VALUE (repeatable). Highest layer.",
        ),
    ] = None,
) -> None:
    """gmx-agent: CLI-first GROMACS trajectory analysis agent."""
    # Generate the trace id first so a failing load_settings() still has one
    # to report. Everything below can fail -- load_settings() on a bad env
    # var (translated to a one-line UserInputError there, not pydantic's raw
    # ValidationError dump), configure_logging() on an unwritable log
    # directory -- and none of it may be reported via the logger, since the
    # logger may not exist yet or may be exactly what is broken.
    # report_and_exit() below is called with no logger for that reason.
    # `--set` is parsed here so every command (not only `config show`) sees
    # the CLI layer of the five-layer precedence.
    trace_id = uuid.uuid4().hex[:12]
    set_trace_id(trace_id)
    try:
        cli_overrides = parse_set_options(set_values or [])
        settings = load_settings(cli_overrides=cli_overrides)
        configure_logging(settings)
    except typer.Exit:
        raise
    except Exception as exc:
        report_and_exit(exc, trace_id=trace_id, verbose=verbose)
        return
    ctx.obj = AppState(
        settings=settings,
        trace_id=trace_id,
        verbose=verbose,
        cli_overrides=cli_overrides,
    )


app.command(name="plan")(plan_command)
app.command(name="chat")(chat_command)
app.command(name="benchmark")(benchmark_command)
app.command(name="doctor")(doctor_command)
