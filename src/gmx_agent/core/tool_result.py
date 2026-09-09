"""Tool-result envelope: a JSON projection of SkillResult plus the error taxonomy.

This type does not add retry, backend, or error semantics of its own. Backend
attribution uses `serialized_backend` (calls_backend=False → JSON null).
`retriable` is `RetryPolicy.RETRIABLE` on the classified error, nothing else.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from gmx_agent.core.errors import RetryPolicy
from gmx_agent.core.orchestrator import StepExecution
from gmx_agent.core.run_serialization import metrics_to_json, serialized_backend
from gmx_agent.core.skill import SkillStatus


def _target_execution(executions: Sequence[StepExecution], target: str) -> StepExecution | None:
    for execution in executions:
        if execution.skill == target:
            return execution
    return None


def _status_for(execution: StepExecution | None) -> str:
    if execution is None:
        return SkillStatus.FAILED.value
    if execution.blocked:
        return SkillStatus.BLOCKED.value
    if execution.error is not None:
        return SkillStatus.FAILED.value
    if execution.result is not None:
        return execution.result.status.value
    return SkillStatus.FAILED.value


def _artifact_refs(executions: Sequence[StepExecution]) -> list[dict[str, str]]:
    refs: list[dict[str, str]] = []
    for execution in executions:
        if execution.result is None:
            continue
        for artifact in execution.result.artifacts:
            refs.append({"kind": artifact.kind, "path": str(artifact.path)})
    return refs


def _warnings(executions: Sequence[StepExecution]) -> list[str]:
    warnings: list[str] = []
    for execution in executions:
        if execution.result is None:
            continue
        warnings.extend(execution.result.warnings)
    return warnings


def project_tool_result(
    *,
    target: str,
    executions: Sequence[StepExecution],
    trace_id: str,
    run_dir: Path | None,
    configured_backend: str | None = None,
) -> dict[str, Any]:
    execution = _target_execution(executions, target)
    error = execution.error if execution is not None else None
    result = execution.result if execution is not None else None
    backend_name = (result.backend_used if result is not None else None) or configured_backend
    return {
        "status": _status_for(execution),
        "retriable": error.retry_policy is RetryPolicy.RETRIABLE if error is not None else False,
        "error_type": type(error).__name__ if error is not None else None,
        "user_actionable_message": error.message if error is not None else None,
        "metrics": metrics_to_json(result.metrics) if result is not None else {},
        "artifacts": _artifact_refs(executions),
        "warnings": _warnings(executions),
        "trace_id": trace_id,
        "run_dir": str(run_dir) if run_dir is not None else None,
        "backend": serialized_backend(target, backend_name),
        "duration_s": (
            result.duration_s
            if result is not None
            else (execution.duration_s if execution is not None else 0.0)
        ),
    }


__all__ = ["project_tool_result"]
