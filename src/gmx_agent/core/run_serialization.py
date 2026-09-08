"""Domain-object ↔ JSON conversions for run trace persistence.

Serializes `Metric`/`SkillResult`/`StepExecution` into `TraceStep` records
written by `core.run_directory.write_trace`, and rebuilds `SkillResult` from
cached trace steps on `--resume`.
"""

from __future__ import annotations

from collections.abc import Sequence

from gmx_agent.core.artifact import InputFile
from gmx_agent.core.dag import PlanStep
from gmx_agent.core.errors import InternalError
from gmx_agent.core.orchestrator import StepCachePolicy, StepExecution
from gmx_agent.core.skill import Metric, MetricKind, SkillResult, SkillStatus
from gmx_agent.core.trace_schema import TraceRecord, TraceStep
from gmx_agent.skills.registry import get_skill

_REUSABLE_STATUSES = frozenset({SkillStatus.OK.value, SkillStatus.SKIPPED.value})


def metrics_to_json(metrics: dict[str, Metric]) -> dict[str, dict[str, object]]:
    return {
        name: {"value": metric.value, "unit": metric.unit, "kind": metric.kind.value}
        for name, metric in metrics.items()
    }


def _metric_value(raw: object, kind: MetricKind) -> float | str | bool:
    # Dispatch on `kind`, not `type(raw)`: a stored value's own JSON type
    # (e.g. a bare `1.0`/`0.0` for a BOOLEAN metric, see `Metric.__doc__`)
    # is not enough to tell floats, counts, booleans, and prose apart.
    if kind is MetricKind.TEXT:
        return str(raw)
    if kind is MetricKind.BOOLEAN:
        return bool(raw)
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
        return 0.0
    return float(raw)


def metrics_from_json(raw: dict[str, dict[str, object]]) -> dict[str, Metric]:
    rebuilt: dict[str, Metric] = {}
    for name, item in raw.items():
        kind = MetricKind(str(item.get("kind") or MetricKind.FLOAT.value))
        rebuilt[name] = Metric(
            value=_metric_value(item["value"], kind),
            unit=str(item.get("unit") or ""),
            kind=kind,
        )
    return rebuilt


def previous_step_for_skill(record: TraceRecord, skill_name: str) -> TraceStep | None:
    for step in record.steps:
        if step.skill == skill_name:
            return step
    return None


def can_reuse_step(previous: TraceStep | None, fingerprint: str) -> bool:
    if previous is None or not fingerprint:
        return False
    if previous.status not in _REUSABLE_STATUSES:
        return False
    return bool(previous.fingerprint) and previous.fingerprint == fingerprint


def _serialized_backend(skill_name: str, configured: str | None) -> str | None:
    if not get_skill(skill_name).calls_backend:
        return None
    return configured


def result_from_cached_step(step: TraceStep, input_files: list[InputFile]) -> SkillResult:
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


def trace_step_from_result(result: SkillResult, fingerprint: str) -> TraceStep:
    return TraceStep(
        skill=result.skill,
        status=result.status.value,
        backend=_serialized_backend(result.skill, result.backend_used),
        duration_s=result.duration_s,
        cache_hit=result.cache_hit,
        warnings=result.warnings,
        artifacts=result.artifacts,
        fingerprint=fingerprint,
        metrics=metrics_to_json(result.metrics),
    )


def trace_step_from_execution(
    execution: StepExecution,
    *,
    backend_name: str,
) -> TraceStep:
    recorded_backend = _serialized_backend(execution.skill, backend_name)
    if execution.blocked:
        return TraceStep(
            skill=execution.skill,
            status=SkillStatus.BLOCKED.value,
            backend=recorded_backend,
            duration_s=0.0,
            cache_hit=False,
            warnings=[],
            artifacts=[],
            fingerprint="",
        )
    if execution.error is not None:
        return TraceStep(
            skill=execution.skill,
            status=SkillStatus.FAILED.value,
            backend=recorded_backend,
            duration_s=execution.duration_s,
            cache_hit=False,
            warnings=[],
            artifacts=[],
            error={"type": type(execution.error).__name__, "message": execution.error.message},
            fingerprint=execution.fingerprint,
        )
    if execution.result is None:
        raise InternalError(
            f"StepExecution for '{execution.skill}' has neither blocked, error, nor result set"
        )
    return trace_step_from_result(execution.result, execution.fingerprint)


def interrupted_trace_step(skill_name: str, *, backend_name: str) -> TraceStep:
    """A step that never got a `StepExecution` record because a
    `KeyboardInterrupt`/`SystemExit` hit before (or while) it ran. Not
    `FAILED`: the skill did not raise, and `can_reuse_step` must never treat
    it as a cache hit on `--resume`, which the dedicated `INTERRUPTED`
    status (not in `_REUSABLE_STATUSES`) guarantees regardless of what
    `fingerprint` would say.
    """
    return TraceStep(
        skill=skill_name,
        status=SkillStatus.INTERRUPTED.value,
        backend=_serialized_backend(skill_name, backend_name),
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
        interrupted_trace_step(step.skill, backend_name=backend_name)
        for step in plan_steps
        if step.skill not in done_skills
    )
    return steps


def cached_execution(
    skill_name: str,
    *,
    previous_step: TraceStep,
    input_files: list[InputFile],
    fingerprint: str,
) -> StepExecution:
    result = result_from_cached_step(previous_step, input_files)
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
) -> StepCachePolicy:
    def lookup(
        skill_name: str,
        fingerprint: str,
        input_files: tuple[InputFile, ...],
    ) -> StepExecution | None:
        previous_step = previous_step_for_skill(previous_trace, skill_name)
        if previous_step is None or not can_reuse_step(previous_step, fingerprint):
            return None
        return cached_execution(
            skill_name,
            previous_step=previous_step,
            input_files=list(input_files),
            fingerprint=fingerprint,
        )

    return lookup


__all__ = [
    "can_reuse_step",
    "cached_execution",
    "interrupted_trace_step",
    "metrics_from_json",
    "metrics_to_json",
    "previous_step_for_skill",
    "result_from_cached_step",
    "run_step_cache_policy",
    "trace_step_from_execution",
    "trace_step_from_result",
    "trace_steps_for_interrupted_plan",
]
