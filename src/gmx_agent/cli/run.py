"""The `gmxa run <skill>` command group.

Each registered skill gets its own subcommand, built dynamically from its
`Params` model (see `cli.params`). Multi-skill DAG runs use
``gmxa run rmsd rmsf`` (two or more skill names before options). Shared CLI
fields with the same name apply to every skill in the run.
"""

from __future__ import annotations

import typer

from gmx_agent.cli.run_commands import register_skill_commands
from gmx_agent.cli.run_execute import (
    _persist_interrupted_and_exit,
    persist_interrupted_and_exit,
    run_from_targets,
)
from gmx_agent.cli.run_group import RunSkillGroup
from gmx_agent.cli.run_output import (
    _announce_interrupted,
    _emit_json_output,
    _json_output_mode,
    _print_result,
    _rich_terminal_output,
    _status_console,
    _status_spinner_enabled,
    _summarize_and_exit,
)
from gmx_agent.core.run_directory import plan_step_records
from gmx_agent.skills.registry import get_skill

run_app = typer.Typer(
    cls=RunSkillGroup,
    no_args_is_help=True,
    help="Run one or more analysis skills against a trajectory, or --demo for a built-in sample.",
)

__all__ = [
    "_announce_interrupted",
    "_emit_json_output",
    "_json_output_mode",
    "_persist_interrupted_and_exit",
    "persist_interrupted_and_exit",
    "_print_result",
    "_rich_terminal_output",
    "_status_console",
    "_status_spinner_enabled",
    "_summarize_and_exit",
    "get_skill",
    "plan_step_records",
    "register_skill_commands",
    "run_app",
    "run_from_targets",
]
