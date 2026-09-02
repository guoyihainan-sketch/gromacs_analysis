"""The `gmxa run <skill>` command group.

Each registered skill gets its own subcommand, built dynamically from its
`Params` model (see `cli.params`). This is a breaking structural change from
ticket 01's flat `run` placeholder, budgeted for by this ticket.
"""

from __future__ import annotations

import inspect
import logging
import traceback
from typing import Any

import typer

from gmx_agent.backends.base import Backend
from gmx_agent.backends.registry import resolve_backend
from gmx_agent.cli.params import build_params_signature
from gmx_agent.cli.state import AppState
from gmx_agent.core.errors import BackendError, classify
from gmx_agent.core.skill import Skill, SkillContext, SkillResult
from gmx_agent.skills.registry import all_skills

run_app = typer.Typer(
    no_args_is_help=True,
    help="Run an analysis skill against a trajectory, or --demo for a built-in sample.",
)

_logger = logging.getLogger("gmx_agent.cli.run")


def _validate_capabilities(skill_cls: type[Skill], backend: Backend) -> None:
    missing = skill_cls.required_capabilities - backend.capabilities
    if missing:
        names = ", ".join(sorted(capability.value for capability in missing))
        raise BackendError(
            f"backend '{backend.name}' does not support required capability: {names}"
        )


def _print_result(result: SkillResult) -> None:
    typer.echo(f"{result.skill} ({result.backend_used} backend, {result.duration_s:.3f}s)")
    for metric_name, value in result.metrics.items():
        unit = result.units.get(metric_name, "")
        if metric_name == "rmsd_converged":
            typer.echo(f"  converged: {'yes' if value else 'no'}")
        elif unit == "count":
            typer.echo(f"  {metric_name}: {int(value)}")
        else:
            typer.echo(f"  {metric_name}: {value:.6f} {unit}")
    for warning in result.warnings:
        typer.echo(f"warning: {warning}", err=True)


def _fail(exc: BaseException, state: AppState) -> None:
    """Report a real error the way users are entitled to see one: one line of
    prose plus a trace id, never a traceback (unless --verbose asked for it).
    The full stack always goes to the log file, regardless of --verbose.
    """
    error = classify(exc)
    _logger.error("skill run failed: %s", error, exc_info=exc)
    typer.echo(f"{error} (trace_id: {state.trace_id})", err=True)
    if state.verbose:
        typer.echo("", err=True)
        traceback.print_exc()
    raise typer.Exit(code=1)


def _build_run_command(skill_cls: type[Skill]) -> Any:
    params_model = skill_cls.Params
    params_signature = build_params_signature(params_model)

    def _command(ctx: typer.Context, **kwargs: Any) -> None:
        state: AppState = ctx.obj
        try:
            params = params_model(**kwargs)
            backend = resolve_backend(state.settings.default_backend)
            _validate_capabilities(skill_cls, backend)
            skill_ctx = SkillContext(
                backend=backend, settings=state.settings, trace_id=state.trace_id
            )
            result = skill_cls().run(skill_ctx, params)
        except Exception as exc:  # classified and reported at this CLI boundary
            _fail(exc, state)
            return
        _print_result(result)

    context_parameter = inspect.Parameter(
        "ctx", inspect.Parameter.POSITIONAL_OR_KEYWORD, annotation=typer.Context
    )
    _command.__signature__ = inspect.Signature(  # type: ignore[attr-defined]
        [context_parameter, *params_signature.parameters.values()]
    )
    _command.__doc__ = skill_cls.description
    _command.__name__ = f"run_{skill_cls.name}"
    return _command


def register_skill_commands() -> None:
    """Wire every registered skill up as a `run_app` subcommand. Call once at CLI startup."""
    for skill_name, skill_cls in all_skills().items():
        run_app.command(name=skill_name)(_build_run_command(skill_cls))
