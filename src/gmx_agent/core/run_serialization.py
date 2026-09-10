"""Domain-object ↔ JSON conversions for run trace persistence.

Serializes `Metric`/`SkillResult`/`StepExecution` into `TraceStep` records
written by `core.run_directory.write_trace`, and rebuilds `SkillResult` from
cached trace steps on `--resume`.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from pathlib import Path

from gmx_agent.core.artifact import InputFile, contained_artifact_path, sha256_file
from gmx_agent.core.dag import PlanStep
from gmx_agent.core.errors import InternalError, UserInputError
from gmx_agent.core.orchestrator import StepCachePolicy, StepExecution
from gmx_agent.core.skill import Metric, MetricKind, SkillResult, SkillStatus
from gmx_agent.core.trace_schema import TraceRecord, TraceStep
from gmx_agent.skills.registry import get_skill

_REUSABLE_STATUSES = frozenset({SkillStatus.OK.value, SkillStatus.SKIPPED.value})
_logger = logging.getLogger(__name__)


def metrics_to_json(metrics: dict[str, Metric]) -> dict[str, dict[str, object]]:
    return {
        name: {"value": metric.value, "unit": metric.unit, "kind": metric.kind.value}
        for name, metric in metrics.items()
    }


def _metric_value(raw: object, kind: MetricKind, *, name: str) -> float | str | bool:
    # Dispatch on `kind`, not `type(raw)`: a stored value's own JSON type
    # (e.g. a bare `1.0`/`0.0` for a BOOLEAN metric, see `Metric.__doc__`)
    # is not enough to tell floats, counts, booleans, and prose apart.
    if kind is MetricKind.TEXT:
        return str(raw)
    if kind is MetricKind.BOOLEAN:
        return bool(raw)
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
        raise UserInputError(
            f"Metric {name!r} in trace.json has a non-numeric value {raw!r}; "
            "this run directory is not complete enough to use with --resume."
        )
    try:
        return float(raw)
    except (TypeError, ValueError) as exc:
        raise UserInputError(
            f"Metric {name!r} in trace.json has a non-numeric value {raw!r}; "
            "this run directory is not complete enough to use with --resume."
        ) from exc


def metrics_from_json(raw: dict[str, dict[str, object]]) -> dict[str, Metric]:
    rebuilt: dict[str, Metric] = {}
    for name, item in raw.items():
        kind = MetricKind(str(item.get("kind") or MetricKind.FLOAT.value))
        rebuilt[name] = Metric(
            value=_metric_value(item["value"], kind, name=name),
            unit=str(item.get("unit") or ""),
            kind=kind,
        )
    return rebuilt


def _previous_step_for_skill(record: TraceRecord, skill_name: str) -> TraceStep | None:
    for step in record.steps:
        if step.skill == skill_name:
            return step
    return None


def _cached_artifact_reuse_blocker(run_dir: Path, step: TraceStep) -> str | None:
    """Why this cached step must not be reused, or None if artifacts check out.

    Always hashes recorded artifacts. They are skill products (csv/json/png),
    not trajectories, so chunked sha256 is the same work already done when
    Artifact.fingerprint was written.
    """
    for artifact in step.artifacts:
        path = contained_artifact_path(run_dir, artifact.path)
        if path is None:
            return f"artifact {artifact.path} is outside the run directory"
        if not path.is_file():
            return f"artifact {artifact.path} is missing from the run directory"
        if not artifact.fingerprint:
            return f"artifact {artifact.path} has no recorded content fingerprint"
        if sha256_file(path) != artifact.fingerprint:
            return f"artifact {artifact.path} content does not match the recorded fingerprint"
    return None


def _can_reuse_step(previous: TraceStep | None, fingerprint: str) -> bool:
    if previous is None or not fingerprint:
        return False
    if previous.status not in _REUSABLE_STATUSES:
        return False
    return bool(previous.fingerprint) and previous.fingerprint == fingerprint


def serialized_backend(skill_name: str, configured: str | None) -> str | None:
    if not get_skill(skill_name).calls_backend:
        return None
    return configured


def _result_from_cached_step(step: TraceStep, input_files: list[InputFile]) -> SkillResult:
    return SkillResult(
        skill=step.skill,
        status=SkillStatus.SKIPPED,
        metrics=metrics_from_json(step.metrics or {}),
        warnings=list(step.warnings),
        duration_s=0.0,
        backend_used=step.backend or "",
        cache_hit=True,
        artifacts=list(step.artifacts),
        input_files=input_files,
    )


def _trace_step_from_result(result: SkillResult, fingerprint: str) -> TraceStep:
    return TraceStep(
        skill=result.skill,
        status=result.status.value,
        backend=serialized_backend(result.skill, result.backend_used),
        duration_s=result.duration_s,
        cache_hit=result.cache_hit,
        warnings=result.warnings,
        artifacts=result.artifacts,
        fingerprint=fingerprint,
        metrics=metrics_to_json(result.metrics),
        worker_pid=None,
    )


def _with_worker_identity(step: TraceStep, execution: StepExecution) -> TraceStep:
    return TraceStep(
        skill=step.skill,
        status=step.status,
        backend=step.backend,
        duration_s=step.duration_s,
        cache_hit=step.cache_hit,
        warnings=step.warnings,
        artifacts=step.artifacts,
        error=step.error,
        fingerprint=step.fingerprint,
        metrics=step.metrics,
        worker_pid=execution.worker_pid,
        worker_trace_id=execution.worker_trace_id,
    )


def trace_step_from_execution(
    execution: StepExecution,
    *,
    backend_name: str,
) -> TraceStep:
    recorded_backend = serialized_backend(execution.skill, backend_name)
    if execution.blocked:
        return _with_worker_identity(
            TraceStep(
                skill=execution.skill,
                status=SkillStatus.BLOCKED.value,
                backend=recorded_backend,
                duration_s=0.0,
                cache_hit=False,
                warnings=[],
                artifacts=[],
                fingerprint="",
            ),
            execution,
        )
    if execution.error is not None:
        return _with_worker_identity(
            TraceStep(
                skill=execution.skill,
                status=SkillStatus.FAILED.value,
                backend=recorded_backend,
                duration_s=execution.duration_s,
                cache_hit=False,
                warnings=[],
                artifacts=[],
                error={"type": type(execution.error).__name__, "message": execution.error.message},
                fingerprint=execution.fingerprint,
            ),
            execution,
        )
    if execution.result is None:
        raise InternalError(
            f"StepExecution for '{execution.skill}' has neither blocked, error, nor result set"
        )
    return _with_worker_identity(
        _trace_step_from_result(execution.result, execution.fingerprint),
        execution,
    )


def _interrupted_trace_step(skill_name: str, *, backend_name: str) -> TraceStep:
    """A step that never got a `StepExecution` record because a
    `KeyboardInterrupt`/`SystemExit` hit before (or while) it ran. Not
    `FAILED`: the skill did not raise, and `_can_reuse_step` must never treat
    it as a cache hit on `--resume`, which the dedicated `INTERRUPTED`
    status (not in `_REUSABLE_STATUSES`) guarantees regardless of what
    `fingerprint` would say.
    """
    return TraceStep(
        skill=skill_name,
        status=SkillStatus.INTERRUPTED.value,
        backend=serialized_backend(skill_name, backend_name),
        duration_s=0.0,
        cache_hit=False,
        warnings=[],
        artifacts=[],
        fingerprint="",
    )


def trace_steps_for_interrupted_plan(
    plan_steps: Sequence[PlanStep],
    executions: list[StepExecution],
    *,
    backend_name: str,
) -> list[TraceStep]:
    """Every planned step accounted for after an interrupt: steps that
    finished (however they finished) keep their real status via
    `trace_step_from_execution`; anything without an execution record yet
    (in progress or never started) is recorded `INTERRUPTED`.
    """
    steps = [
        trace_step_from_execution(execution, backend_name=backend_name) for execution in executions
    ]
    done_skills = {execution.skill for execution in executions}
    steps.extend(
        _interrupted_trace_step(step.skill, backend_name=backend_name)
        for step in plan_steps
        if step.skill not in done_skills
    )
    return steps


def _cached_execution(
    skill_name: str,
    *,
    previous_step: TraceStep,
    input_files: list[InputFile],
    fingerprint: str,
) -> StepExecution:
    result = _result_from_cached_step(previous_step, input_files)
    return StepExecution(
        skill=skill_name,
        result=result,
        error=None,
        duration_s=0.0,
        fingerprint=fingerprint,
        input_files=tuple(input_files),
    )


def run_step_cache_policy(
    previous_trace: TraceRecord,
    *,
    run_dir: Path,
) -> StepCachePolicy:
    def lookup(
        skill_name: str,
        fingerprint: str,
        input_files: tuple[InputFile, ...],
    ) -> StepExecution | None:
        previous_step = _previous_step_for_skill(previous_trace, skill_name)
        if previous_step is None or not _can_reuse_step(previous_step, fingerprint):
            return None
        blocker = _cached_artifact_reuse_blocker(run_dir, previous_step)
        if blocker is not None:
            _logger.warning(
                "Refusing to reuse cached step '%s': %s; re-running.",
                skill_name,
                blocker,
            )
            return None
        return _cached_execution(
            skill_name,
            previous_step=previous_step,
            input_files=list(input_files),
            fingerprint=fingerprint,
        )

    return lookup


__all__ = [
    "metrics_from_json",
    "metrics_to_json",
    "run_step_cache_policy",
    "serialized_backend",
    "trace_step_from_execution",
    "trace_steps_for_interrupted_plan",
]
