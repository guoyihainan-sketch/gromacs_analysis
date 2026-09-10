"""Tool-result envelope is a projection of SkillResult plus the error taxonomy."""

from __future__ import annotations

import json
from pathlib import Path

import gmx_agent.skills  # noqa: F401 -- register built-in skills for serialized_backend
from gmx_agent.core.errors import BackendError, UserInputError
from gmx_agent.core.orchestrator import StepExecution
from gmx_agent.core.skill import Metric, MetricKind, SkillResult, SkillStatus
from gmx_agent.core.tool_result import project_tool_result


def _ok_execution(skill: str, *, backend_used: str = "mdanalysis") -> StepExecution:
    return StepExecution(
        skill=skill,
        result=SkillResult(
            skill=skill,
            status=SkillStatus.OK,
            metrics={"n_frames": Metric(1.0, kind=MetricKind.COUNT)},
            backend_used=backend_used,
        ),
        error=None,
        duration_s=0.1,
        fingerprint="fp",
        input_files=(),
    )


def _failed_execution(skill: str, error: UserInputError | BackendError) -> StepExecution:
    return StepExecution(
        skill=skill,
        result=None,
        error=error,
        duration_s=0.05,
        fingerprint="fp",
        input_files=(),
    )


def _blocked_execution(skill: str) -> StepExecution:
    return StepExecution(
        skill=skill,
        result=None,
        error=None,
        duration_s=0.0,
        fingerprint="",
        input_files=(),
        blocked=True,
    )


def _interrupted_execution(skill: str) -> StepExecution:
    return StepExecution(
        skill=skill,
        result=SkillResult(
            skill=skill,
            status=SkillStatus.INTERRUPTED,
            metrics={},
            backend_used="mdanalysis",
        ),
        error=None,
        duration_s=0.2,
        fingerprint="fp",
        input_files=(),
    )


def test_envelope_backend_is_null_for_in_skill_compute() -> None:
    run_dir = Path("runs/demo")
    for skill in ("pca", "fel", "end2end"):
        envelope = project_tool_result(
            target=skill,
            executions=[_ok_execution(skill)],
            trace_id="trace-in-skill",
            run_dir=run_dir,
        )
        assert envelope["backend"] is None, skill
        assert envelope["status"] == SkillStatus.OK.value
        assert envelope["retriable"] is False
        assert envelope["error_type"] is None


def test_envelope_backend_uses_serialized_backend_for_compute_skills() -> None:
    envelope = project_tool_result(
        target="rmsd",
        executions=[_ok_execution("rmsd", backend_used="mdanalysis")],
        trace_id="trace-rmsd",
        run_dir=Path("runs/demo"),
    )
    assert envelope["backend"] == "mdanalysis"


def test_user_input_error_envelope_is_not_retriable() -> None:
    envelope = project_tool_result(
        target="rmsd",
        executions=[_failed_execution("rmsd", UserInputError("bad selection"))],
        trace_id="trace-user",
        run_dir=Path("runs/failed"),
    )
    assert envelope["status"] == SkillStatus.FAILED.value
    assert envelope["retriable"] is False
    assert envelope["error_type"] == "UserInputError"
    assert envelope["user_actionable_message"] == "bad selection"


def test_blocked_envelope_keeps_status_and_has_user_actionable_message() -> None:
    run_dir = Path("runs/blocked")
    envelope = project_tool_result(
        target="fel",
        executions=[
            _failed_execution("pca", BackendError("pca died")),
            _blocked_execution("fel"),
        ],
        trace_id="trace-blocked",
        run_dir=run_dir,
    )
    assert envelope["status"] == SkillStatus.BLOCKED.value
    assert envelope["error_type"] is None
    assert envelope["user_actionable_message"]
    assert envelope["status"] not in {SkillStatus.OK.value, SkillStatus.SKIPPED.value}


def test_interrupted_envelope_keeps_status_and_has_user_actionable_message() -> None:
    run_dir = Path("runs/interrupted")
    envelope = project_tool_result(
        target="rmsd",
        executions=[_interrupted_execution("rmsd")],
        trace_id="trace-interrupted",
        run_dir=run_dir,
    )
    assert envelope["status"] == SkillStatus.INTERRUPTED.value
    assert envelope["error_type"] is None
    assert envelope["user_actionable_message"]
    assert envelope["status"] not in {SkillStatus.OK.value, SkillStatus.SKIPPED.value}


def test_backend_error_envelope_is_retriable() -> None:
    envelope = project_tool_result(
        target="rmsd",
        executions=[_failed_execution("rmsd", BackendError("gmx exited 1"))],
        trace_id="trace-backend",
        run_dir=Path("runs/failed"),
    )
    assert envelope["status"] == SkillStatus.FAILED.value
    assert envelope["retriable"] is True
    assert envelope["error_type"] == "BackendError"
    assert envelope["user_actionable_message"] == "gmx exited 1"


def test_envelope_serialization_is_clipped_to_the_byte_cap() -> None:
    run_dir = Path("runs/huge")
    cap = 800
    execution = StepExecution(
        skill="rmsd",
        result=SkillResult(
            skill="rmsd",
            status=SkillStatus.OK,
            metrics={f"metric_{index}": Metric(float(index)) for index in range(80)},
            warnings=[f"warning-{index}-" + ("x" * 40) for index in range(80)],
            backend_used="mdanalysis",
        ),
        error=None,
        duration_s=1.0,
        fingerprint="fp",
        input_files=(),
    )
    envelope = project_tool_result(
        target="rmsd",
        executions=[execution],
        trace_id="trace-huge",
        run_dir=run_dir,
        max_bytes=cap,
    )
    serialized = json.dumps(envelope, ensure_ascii=False).encode("utf-8")
    assert len(serialized) <= cap
    joined = " ".join(envelope["warnings"])
    assert "clip" in joined.lower()
    assert str(run_dir) in joined


def test_oversized_backend_error_keeps_truncated_user_actionable_message() -> None:
    """A 1 MiB backend capture (gmx_capture_max_bytes default) exceeds the
    65536-byte envelope cap; clipping must keep a truncated message, not None.
    """
    run_dir = Path("runs/huge-backend-error")
    cap = 65_536
    message_body = "E" * 1_048_576
    envelope = project_tool_result(
        target="rmsd",
        executions=[_failed_execution("rmsd", BackendError(message_body))],
        trace_id="trace-huge-error",
        run_dir=run_dir,
        max_bytes=cap,
    )
    serialized = json.dumps(envelope, ensure_ascii=False).encode("utf-8")
    kept = envelope["user_actionable_message"]
    assert isinstance(kept, str)
    assert kept
    assert kept.startswith("E" * 32)
    assert "truncated" in kept.lower()
    assert len(kept) < 1_048_576
    assert len(serialized) <= cap
    assert envelope["status"] == SkillStatus.FAILED.value
    assert envelope["error_type"] == "BackendError"
    joined = " ".join(envelope["warnings"])
    assert "clip" in joined.lower()
    assert str(run_dir) in joined
