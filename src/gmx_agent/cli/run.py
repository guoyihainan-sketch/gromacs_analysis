"""The `gmxa run <skill>` command group.

Each registered skill gets its own subcommand, built dynamically from its
`Params` model (see `cli.params`). This is a breaking structural change from
ticket 01's flat `run` placeholder, budgeted for by this ticket.
"""

from __future__ import annotations

import inspect
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import typer

from gmx_agent.backends.base import Backend
from gmx_agent.backends.registry import resolve_backend
from gmx_agent.cli.errors import report_and_exit
from gmx_agent.cli.params import build_params_signature
from gmx_agent.cli.state import AppState
from gmx_agent.core.artifact import ArtifactStore
from gmx_agent.core.errors import BackendError, classify
from gmx_agent.core.run_directory import (
    TraceStep,
    create_run_directory,
    write_manifest,
    write_plan,
    write_report_placeholder,
    write_trace,
)
from gmx_agent.core.skill import Skill, SkillContext, SkillResult, SkillStatus
from gmx_agent.core.version import tool_version
from gmx_agent.skills.registry import all_skills

run_app = typer.Typer(
    no_args_is_help=True,
    help="Run an analysis skill against a trajectory, or --demo for a built-in sample.",
)

_logger = logging.getLogger("gmx_agent.cli.run")


@dataclass(frozen=True)
class _StartedRun:
    """Everything known once `create_run_directory()` has succeeded.

    Bundled into one value so a single `is not None` check narrows all
    three fields, instead of separate `Optional` locals plus `assert`s.
    """

    run_dir: Path
    created_at: str
    backend: Backend


def _validate_capabilities(skill_cls: type[Skill[Any]], backend: Backend) -> None:
    missing = skill_cls.required_capabilities - backend.capabilities
    if missing:
        names = ", ".join(sorted(capability.value for capability in missing))
        raise BackendError(
            f"backend '{backend.name}' does not support required capability: {names}"
        )


def _print_result(result: SkillResult, run_dir: Path) -> None:
    # Every metric renders itself; the printer no longer needs to know any
    # metric's name or reconstruct its type from a unit string.
    typer.echo(f"{result.skill} ({result.backend_used} backend, {result.duration_s:.3f}s)")
    for metric_name, metric in result.metrics.items():
        typer.echo(f"  {metric_name}: {metric.render()}")
    for warning in result.warnings:
        typer.echo(f"warning: {warning}", err=True)
    typer.echo(f"run directory: {run_dir}")


def _build_run_command(skill_cls: type[Skill[Any]]) -> Any:
    params_model = skill_cls.Params
    params_signature = build_params_signature(params_model)

    def _command(ctx: typer.Context, verbose: bool = False, **kwargs: Any) -> None:
        state: AppState = ctx.obj
        # --verbose is accepted here too (not just before the subcommand) since
        # that is where a user re-running a failed command naturally types it.
        effective_verbose = state.verbose or verbose
        # None until create_run_directory() succeeds: a failure before that
        # point (bad params, unresolvable backend, missing capability) must
        # create nothing on disk -- see the invariant documented in
        # core/run_directory.py.
        started: _StartedRun | None = None
        start = time.monotonic()
        try:
            params = params_model(**kwargs)
            backend = resolve_backend(state.settings.default_backend)
            _validate_capabilities(skill_cls, backend)
            run_dir, created_at = create_run_directory(
                state.settings.run_root, trace_id=state.trace_id
            )
            started = _StartedRun(run_dir=run_dir, created_at=created_at, backend=backend)
            write_plan(run_dir, trace_id=state.trace_id, skill_names=[skill_cls.name])
            skill_ctx = SkillContext(
                backend=backend,
                settings=state.settings,
                trace_id=state.trace_id,
                run_dir=run_dir,
                artifacts=ArtifactStore(),
            )
            _logger.info("running skill '%s' on backend '%s'", skill_cls.name, backend.name)
            result = skill_cls().run(skill_ctx, params)
        except Exception as exc:  # classified and reported at this CLI boundary
            if started is not None:
                error = classify(exc)
                # inputs are empty here: they ride on SkillResult.input_files,
                # and there is no SkillResult on a failed run -- accepted as
                # honest for this ticket, see core/run_directory.py.
                write_manifest(
                    started.run_dir,
                    trace_id=state.trace_id,
                    tool_version=tool_version(),
                    settings=state.settings,
                    input_files=[],
                    created_at=started.created_at,
                )
                write_trace(
                    started.run_dir,
                    trace_id=state.trace_id,
                    steps=[
                        TraceStep(
                            skill=skill_cls.name,
                            status=SkillStatus.FAILED.value,
                            backend=started.backend.name,
                            duration_s=time.monotonic() - start,
                            cache_hit=False,
                            warnings=[],
                            artifacts=[],
                            error={"type": type(error).__name__, "message": error.message},
                        )
                    ],
                )
                write_report_placeholder(started.run_dir, trace_id=state.trace_id)
            report_and_exit(exc, trace_id=state.trace_id, verbose=effective_verbose, logger=_logger)
            return
        run_dir = started.run_dir
        _logger.info(
            "skill '%s' completed in %.3fs (backend '%s')",
            result.skill,
            result.duration_s,
            result.backend_used,
        )
        write_manifest(
            run_dir,
            trace_id=state.trace_id,
            tool_version=tool_version(),
            settings=state.settings,
            input_files=result.input_files,
            created_at=started.created_at,
        )
        write_trace(
            run_dir,
            trace_id=state.trace_id,
            steps=[
                TraceStep(
                    skill=result.skill,
                    status=result.status.value,
                    backend=result.backend_used,
                    duration_s=result.duration_s,
                    cache_hit=result.cache_hit,
                    warnings=result.warnings,
                    artifacts=result.artifacts,
                )
            ],
        )
        write_report_placeholder(run_dir, trace_id=state.trace_id)
        _print_result(result, run_dir)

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
