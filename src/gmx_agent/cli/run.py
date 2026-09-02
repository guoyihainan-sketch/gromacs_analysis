"""The `gmxa run <skill>` command group.

Each registered skill gets its own subcommand, built dynamically from its
`Params` model (see `cli.params`). This is a breaking structural change from
ticket 01's flat `run` placeholder, budgeted for by this ticket.
"""

from __future__ import annotations

import inspect
import logging
from typing import Any

import typer

from gmx_agent.backends.base import Backend
from gmx_agent.backends.registry import resolve_backend
from gmx_agent.cli.errors import report_and_exit
from gmx_agent.cli.params import build_params_signature
from gmx_agent.cli.state import AppState
from gmx_agent.core.errors import BackendError
from gmx_agent.core.skill import Skill, SkillContext, SkillResult
from gmx_agent.skills.registry import all_skills

run_app = typer.Typer(
    no_args_is_help=True,
    help="Run an analysis skill against a trajectory, or --demo for a built-in sample.",
)

_logger = logging.getLogger("gmx_agent.cli.run")


def _validate_capabilities(skill_cls: type[Skill[Any]], backend: Backend) -> None:
    missing = skill_cls.required_capabilities - backend.capabilities
    if missing:
        names = ", ".join(sorted(capability.value for capability in missing))
        raise BackendError(
            f"backend '{backend.name}' does not support required capability: {names}"
        )


def _print_result(result: SkillResult) -> None:
    # Every metric renders itself; the printer no longer needs to know any
    # metric's name or reconstruct its type from a unit string.
    typer.echo(f"{result.skill} ({result.backend_used} backend, {result.duration_s:.3f}s)")
    for metric_name, metric in result.metrics.items():
        typer.echo(f"  {metric_name}: {metric.render()}")
    for warning in result.warnings:
        typer.echo(f"warning: {warning}", err=True)


def _build_run_command(skill_cls: type[Skill[Any]]) -> Any:
    params_model = skill_cls.Params
    params_signature = build_params_signature(params_model)

    def _command(ctx: typer.Context, verbose: bool = False, **kwargs: Any) -> None:
        state: AppState = ctx.obj
        # --verbose is accepted here too (not just before the subcommand) since
        # that is where a user re-running a failed command naturally types it.
        effective_verbose = state.verbose or verbose
        try:
            params = params_model(**kwargs)
            backend = resolve_backend(state.settings.default_backend)
            _validate_capabilities(skill_cls, backend)
            skill_ctx = SkillContext(
                backend=backend, settings=state.settings, trace_id=state.trace_id
            )
            _logger.info("running skill '%s' on backend '%s'", skill_cls.name, backend.name)
            result = skill_cls().run(skill_ctx, params)
        except Exception as exc:  # classified and reported at this CLI boundary
            report_and_exit(exc, trace_id=state.trace_id, verbose=effective_verbose, logger=_logger)
            return
        _logger.info(
            "skill '%s' completed in %.3fs (backend '%s')",
            result.skill,
            result.duration_s,
            result.backend_used,
        )
        _print_result(result)

    context_parameter = inspect.Parameter(
        "ctx", inspect.Parameter.POSITIONAL_OR_KEYWORD, annotation=typer.Context
    )
    verbose_parameter = inspect.Parameter(
        "verbose",
        inspect.Parameter.KEYWORD_ONLY,
        default=typer.Option(
            False,
            "--verbose",
            help="On error, print the full traceback instead of a one-line summary.",
        ),
        annotation=bool,
    )
    _command.__signature__ = inspect.Signature(  # type: ignore[attr-defined]
        [context_parameter, verbose_parameter, *params_signature.parameters.values()]
    )
    _command.__doc__ = skill_cls.description
    _command.__name__ = f"run_{skill_cls.name}"
    return _command


def register_skill_commands() -> None:
    """Wire every registered skill up as a `run_app` subcommand. Call once at CLI startup."""
    for skill_name, skill_cls in all_skills().items():
        run_app.command(name=skill_name)(_build_run_command(skill_cls))
