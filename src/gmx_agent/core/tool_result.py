"""Tool-result envelope: a JSON projection of SkillResult plus the error taxonomy.

This type does not add retry, backend, or error semantics of its own. Backend
attribution uses `serialized_backend` (calls_backend=False → JSON null).
`retriable` is `RetryPolicy.RETRIABLE` on the classified error, nothing else.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from gmx_agent.config.settings import TOOL_RESULT_MAX_BYTES_DEFAULT
from gmx_agent.core.errors import (
    BackendError,
    GmxAgentError,
    InternalError,
    LLMError,
    RetryPolicy,
    UserInputError,
)
from gmx_agent.core.orchestrator import StepExecution
from gmx_agent.core.run_directory import read_trace
from gmx_agent.core.run_serialization import metrics_from_json, metrics_to_json, serialized_backend
from gmx_agent.core.skill import SkillResult, SkillStatus
from gmx_agent.core.trace_schema import TraceStep
from gmx_agent.skills.registry import all_skills


def _target_execution(executions: Sequence[StepExecution], target: str) -> StepExecution | None:
    for execution in executions:
        if execution.skill == target:
            return execution
    return None


_NON_ERROR_STATUSES = frozenset({SkillStatus.OK.value, SkillStatus.SKIPPED.value})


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


def envelope_is_error(status: object) -> bool:
    """MCP `CallToolResult.is_error`: every status except `ok` and `skipped`."""
    return status not in _NON_ERROR_STATUSES


def _run_dir_label(run_dir: Path | None) -> str:
    return str(run_dir) if run_dir is not None else "(no run directory)"


def _user_actionable_message(
    *,
    status: str,
    error: GmxAgentError | None,
    run_dir: Path | None,
) -> str | None:
    if error is not None:
        return error.message
    if status == SkillStatus.BLOCKED.value:
        return f"Upstream step(s) failed; see {_run_dir_label(run_dir)}."
    if status == SkillStatus.INTERRUPTED.value:
        return f"Run was interrupted; see {_run_dir_label(run_dir)}."
    return None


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


def _encode_envelope(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


_MESSAGE_TRUNCATION_MARK = "...[truncated]"


def _clip_warning(max_bytes: int, run_dir: Path | None) -> str:
    run_dir_label = str(run_dir) if run_dir is not None else "(no run directory)"
    return (
        f"Tool result was clipped because serialized JSON exceeded {max_bytes} bytes; "
        f"the full run is in {run_dir_label}."
    )


def _clip_user_actionable_message(
    envelope: dict[str, Any], *, max_bytes: int, warning: str
) -> dict[str, Any]:
    message = envelope.get("user_actionable_message")

    def payload_for(text: str | None) -> dict[str, Any]:
        return {
            **envelope,
            "metrics": {},
            "artifacts": [],
            "warnings": [warning],
            "user_actionable_message": text,
        }

    if not isinstance(message, str) or not message:
        return payload_for(message if isinstance(message, str) else None)

    low = 0
    high = len(message)
    best = payload_for(_MESSAGE_TRUNCATION_MARK)
    while low <= high:
        mid = (low + high) // 2
        candidate = payload_for(message[:mid] + _MESSAGE_TRUNCATION_MARK)
        if len(_encode_envelope(candidate)) <= max_bytes:
            best = candidate
            low = mid + 1
        else:
            high = mid - 1
    return best


def _clip_to_max_bytes(
    envelope: dict[str, Any], *, max_bytes: int, run_dir: Path | None
) -> dict[str, Any]:
    if len(_encode_envelope(envelope)) <= max_bytes:
        return envelope
    warning = _clip_warning(max_bytes, run_dir)
    metrics = dict(envelope["metrics"])
    artifacts = list(envelope["artifacts"])
    warnings = list(envelope["warnings"])

    def candidate() -> dict[str, Any]:
        return {
            **envelope,
            "metrics": metrics,
            "artifacts": artifacts,
            "warnings": [*warnings, warning],
        }

    payload = candidate()
    while len(_encode_envelope(payload)) > max_bytes:
        if metrics:
            metrics.pop(next(iter(metrics)))
            payload = candidate()
            continue
        if artifacts:
            artifacts.pop()
            payload = candidate()
            continue
        if warnings:
            warnings.pop()
            payload = candidate()
            continue
        return _clip_user_actionable_message(envelope, max_bytes=max_bytes, warning=warning)
    return payload


def project_tool_result(
    *,
    target: str,
    executions: Sequence[StepExecution],
    trace_id: str,
    run_dir: Path | None,
    configured_backend: str | None = None,
    max_bytes: int | None = None,
) -> dict[str, Any]:
    execution = _target_execution(executions, target)
    error = execution.error if execution is not None else None
    result = execution.result if execution is not None else None
    backend_name = (result.backend_used if result is not None else None) or configured_backend
    limit = max_bytes if max_bytes is not None else TOOL_RESULT_MAX_BYTES_DEFAULT
    status = _status_for(execution)
    backend = serialized_backend(target, backend_name) if target in all_skills() else backend_name
    envelope = {
        "status": status,
        "retriable": error.retry_policy is RetryPolicy.RETRIABLE if error is not None else False,
        "error_type": type(error).__name__ if error is not None else None,
        "user_actionable_message": _user_actionable_message(
            status=status, error=error, run_dir=run_dir
        ),
        "metrics": metrics_to_json(result.metrics) if result is not None else {},
        "artifacts": _artifact_refs(executions),
        "warnings": _warnings(executions),
        "trace_id": trace_id,
        "run_dir": str(run_dir) if run_dir is not None else None,
        "backend": backend,
        "duration_s": (
            result.duration_s
            if result is not None
            else (execution.duration_s if execution is not None else 0.0)
        ),
    }
    return _clip_to_max_bytes(envelope, max_bytes=limit, run_dir=run_dir)


_ERROR_BY_NAME: dict[str, type[GmxAgentError]] = {
    "UserInputError": UserInputError,
    "BackendError": BackendError,
    "LLMError": LLMError,
    "InternalError": InternalError,
}


def _execution_from_trace_step(step: TraceStep) -> StepExecution:
    error: GmxAgentError | None = None
    result: SkillResult | None = None
    if step.error is not None:
        error_cls = _ERROR_BY_NAME.get(str(step.error.get("type") or ""), InternalError)
        error = error_cls(str(step.error.get("message") or ""))
    else:
        result = SkillResult(
            skill=step.skill,
            status=SkillStatus(step.status),
            metrics=metrics_from_json(step.metrics or {}),
            warnings=list(step.warnings),
            duration_s=step.duration_s,
            backend_used=step.backend or "",
            cache_hit=step.cache_hit,
            artifacts=list(step.artifacts),
        )
    return StepExecution(
        skill=step.skill,
        result=result,
        error=error,
        duration_s=step.duration_s,
        fingerprint=step.fingerprint,
        input_files=(),
        blocked=step.status == SkillStatus.BLOCKED.value,
        worker_pid=step.worker_pid,
        worker_trace_id=step.worker_trace_id,
    )


def project_tool_result_from_run_dir(
    run_dir: Path,
    *,
    target: str,
    max_bytes: int | None = None,
) -> dict[str, Any]:
    record = read_trace(run_dir)
    return project_tool_result(
        target=target,
        executions=[_execution_from_trace_step(step) for step in record.steps],
        trace_id=record.trace_id,
        run_dir=run_dir,
        max_bytes=max_bytes,
    )


__all__ = ["envelope_is_error", "project_tool_result", "project_tool_result_from_run_dir"]
