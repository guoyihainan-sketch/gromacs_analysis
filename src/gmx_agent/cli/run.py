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
from gmx_agent.core.artifact import ArtifactStore, InputFile
from gmx_agent.core.errors import BackendError, classify
from gmx_agent.core.fingerprint import (
    HASH_MODE_CONTENT,
    HASH_MODE_IDENTITY,
    compute_step_fingerprint,
)
from gmx_agent.core.run_directory import (
    TraceRecord,
    TraceStep,
    create_run_directory,
    read_manifest,
    read_trace,
    resolve_resume_directory,
    write_manifest,
    write_plan,
    write_report_placeholder,
    write_trace,
)
from gmx_agent.core.skill import Metric, MetricKind, Skill, SkillContext, SkillResult, SkillStatus
from gmx_agent.core.version import tool_version
from gmx_agent.skills.registry import all_skills

run_app = typer.Typer(
    no_args_is_help=True,
    help="Run an analysis skill against a trajectory, or --demo for a built-in sample.",
)

_logger = logging.getLogger("gmx_agent.cli.run")

_REUSABLE_STATUSES = frozenset({SkillStatus.OK.value, SkillStatus.SKIPPED.value})


@dataclass(frozen=True)
class _StartedRun:
    """Everything known once a run directory exists (created or resumed).

    Bundled into one value so a single `is not None` check narrows all
    fields, instead of separate `Optional` locals plus `assert`s.
    """

    run_dir: Path
    created_at: str
    backend: Backend
    resumed_from: str | None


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
    cache_note = ", cache hit" if result.cache_hit else ""
    typer.echo(
        f"{result.skill} ({result.backend_used} backend, {result.duration_s:.3f}s{cache_note})"
    )
    for metric_name, metric in result.metrics.items():
        typer.echo(f"  {metric_name}: {metric.render()}")
    for warning in result.warnings:
        typer.echo(f"warning: {warning}", err=True)
    typer.echo(f"run directory: {run_dir}")


def _metrics_to_json(metrics: dict[str, Metric]) -> dict[str, dict[str, object]]:
    return {
        name: {"value": metric.value, "unit": metric.unit, "kind": metric.kind.value}
        for name, metric in metrics.items()
    }


def _metric_value(raw: object) -> float:
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
        return 0.0
    return float(raw)


def _metrics_from_json(raw: dict[str, dict[str, object]]) -> dict[str, Metric]:
    rebuilt: dict[str, Metric] = {}
    for name, item in raw.items():
        rebuilt[name] = Metric(
            value=_metric_value(item["value"]),
            unit=str(item.get("unit") or ""),
            kind=MetricKind(str(item.get("kind") or MetricKind.FLOAT.value)),
        )
    return rebuilt


def _previous_step_for_skill(record: TraceRecord, skill_name: str) -> TraceStep | None:
    for step in record.steps:
        if step.skill == skill_name:
            return step
    return None


def _can_reuse(previous: TraceStep | None, fingerprint: str) -> bool:
    if previous is None or not fingerprint:
        return False
    if previous.status not in _REUSABLE_STATUSES:
        return False
    return bool(previous.fingerprint) and previous.fingerprint == fingerprint


def _result_from_cached_step(step: TraceStep, input_files: list[InputFile]) -> SkillResult:
    return SkillResult(
        skill=step.skill,
        status=SkillStatus.SKIPPED,
        metrics=_metrics_from_json(step.metrics or {}),
        warnings=list(step.warnings),
        duration_s=0.0,
        backend_used=step.backend,
        cache_hit=True,
        artifacts=list(step.artifacts),
        input_files=input_files,
    )


def _trace_step_from_result(result: SkillResult, fingerprint: str) -> TraceStep:
    return TraceStep(
        skill=result.skill,
        status=result.status.value,
        backend=result.backend_used,
        duration_s=result.duration_s,
        cache_hit=result.cache_hit,
        warnings=result.warnings,
        artifacts=result.artifacts,
        fingerprint=fingerprint,
        metrics=_metrics_to_json(result.metrics),
    )


def _build_run_command(skill_cls: type[Skill[Any]]) -> Any:
    params_model = skill_cls.Params
    params_signature = build_params_signature(params_model)

    def _command(
        ctx: typer.Context,
        verbose: bool = False,
        resume: Path | None = None,
        strict_hash: bool = False,
        **kwargs: Any,
    ) -> None:
        state: AppState = ctx.obj
        # --verbose is accepted here too (not just before the subcommand) since
        # that is where a user re-running a failed command naturally types it.
        effective_verbose = state.verbose or verbose
        # None until a run directory exists: a failure before that point
        # (bad params, unresolvable backend, missing capability, or a
        # --resume path that cannot be read) must create nothing on disk --
        # see the invariant documented in core/run_directory.py.
        started: _StartedRun | None = None
        start = time.monotonic()
        step_fingerprint = ""
        try:
            params = params_model(**kwargs)
            backend = resolve_backend(state.settings.default_backend)
            _validate_capabilities(skill_cls, backend)
            previous_trace: TraceRecord | None = None
            if resume is not None:
                run_dir = resolve_resume_directory(resume)
                previous_manifest = read_manifest(run_dir)
                previous_trace = read_trace(run_dir)
                started = _StartedRun(
                    run_dir=run_dir,
                    created_at=previous_manifest.created_at,
                    backend=backend,
                    resumed_from=previous_trace.trace_id,
                )
            else:
                run_dir, created_at = create_run_directory(
                    state.settings.run_root, trace_id=state.trace_id
                )
                started = _StartedRun(
                    run_dir=run_dir,
                    created_at=created_at,
                    backend=backend,
                    resumed_from=None,
                )
            write_plan(run_dir, trace_id=state.trace_id, skill_names=[skill_cls.name])
            skill_ctx = SkillContext(
                backend=backend,
                settings=state.settings,
                trace_id=state.trace_id,
                run_dir=run_dir,
                artifacts=ArtifactStore(),
                strict_hash=strict_hash,
            )
            skill = skill_cls()
            input_files = skill.describe_inputs(params, strict_hash=strict_hash)
            hash_mode = HASH_MODE_CONTENT if strict_hash else HASH_MODE_IDENTITY
            step_fingerprint = compute_step_fingerprint(
                input_files=input_files,
                params=params,
                skill_version=skill_cls.version,
                backend_name=backend.name,
                hash_mode=hash_mode,
            )
            previous_step = (
                _previous_step_for_skill(previous_trace, skill_cls.name)
                if previous_trace is not None
                else None
            )
            if previous_step is not None and _can_reuse(previous_step, step_fingerprint):
                _logger.info(
                    "skipping skill '%s' (cache hit, fingerprint %s)",
                    skill_cls.name,
                    step_fingerprint,
                )
                result = _result_from_cached_step(previous_step, input_files)
            else:
                _logger.info("running skill '%s' on backend '%s'", skill_cls.name, backend.name)
                result = skill.run(skill_ctx, params)
                if result.input_files:
                    input_files = result.input_files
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
                    resumed_from=started.resumed_from,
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
                            fingerprint=step_fingerprint,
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
            resumed_from=started.resumed_from,
            steps=[_trace_step_from_result(result, step_fingerprint)],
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
    resume_parameter = inspect.Parameter(
        "resume",
        inspect.Parameter.KEYWORD_ONLY,
        default=typer.Option(
            None,
            "--resume",
            help=(
                "Continue in an existing run directory, skipping steps whose "
                "fingerprint is unchanged. Does not create a second directory."
            ),
        ),
        annotation=Path | None,
    )
    strict_hash_parameter = inspect.Parameter(
        "strict_hash",
        inspect.Parameter.KEYWORD_ONLY,
        default=typer.Option(
            False,
            "--strict-hash",
            help=(
                "Identify input files by content hash instead of path, size, and "
                "mtime. Large trajectories: hashing reads the whole file."
            ),
        ),
        annotation=bool,
    )
    _command.__signature__ = inspect.Signature(  # type: ignore[attr-defined]
        [
            context_parameter,
            verbose_parameter,
            resume_parameter,
            strict_hash_parameter,
            *params_signature.parameters.values(),
        ]
    )
    _command.__doc__ = skill_cls.description
    _command.__name__ = f"run_{skill_cls.name}"
    return _command


def register_skill_commands() -> None:
    """Wire every registered skill up as a `run_app` subcommand. Call once at CLI startup."""
    for skill_name, skill_cls in all_skills().items():
        run_app.command(name=skill_name)(_build_run_command(skill_cls))
