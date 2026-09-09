"""The run directory: `gmxa run <skill>`'s durable, diffable trace of one
invocation. Turns a stdout-only result into four on-disk metadata
files a user can inspect, or diff against another run directory, after the
process has exited (FR-ART-1/2).

- `manifest.json` -- inputs and config snapshot: trace_id, tool version, the
  absolute path and identity of every input file the run consumed.
- `plan.json` -- the execution plan (just the skills to run; the DAG that
  auto-completes dependencies lives in `core/dag.py`).
- `trace.json` -- what actually happened: per-step duration, backend,
  cache hit, warnings, and the artifacts produced.
- `report.md` -- the human-readable summary: a metrics table,
  every plot inlined by relative path, per-step execution metadata, and all
  warnings, built entirely from `TraceStep`/`Artifact` records already
  written to `trace.json` -- no LLM call.

Only `gmxa run <skill>` creates one of these; the still-unimplemented
`plan`/`chat`/`skills`/`benchmark`/`config` commands do not.

**Invariant: a run directory exists if and only if the skill was actually
about to run.** A failure during parameter validation, backend resolution,
or capability checking happens before `create_run_directory()` is called and
therefore creates nothing on disk. A failure *after* the directory exists
(inside the skill itself) does not delete it or leave it half-written --
the caller (`core/run_lifecycle.py` / `cli/run.py`) still writes all four metadata files, recording
the failure in `trace.json`'s step `status`/`error` fields rather than
erasing the evidence that a run was attempted. This matters for `--resume`:
a directory must never be ambiguous between "the skill failed"
and "the process was interrupted before it could write anything".
"""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from gmx_agent.config.settings import Settings
from gmx_agent.core.artifact import (
    InputFile,
    artifact_from_json,
    artifact_to_json,
    input_file_to_json,
)
from gmx_agent.core.dag import ExecutionPlan
from gmx_agent.core.errors import UserInputError
from gmx_agent.core.orchestrator import StepExecution
from gmx_agent.core.report import REPORT_FILENAME, ReportInterpretation, write_report
from gmx_agent.core.trace_schema import ManifestRecord, PlanStepRecord, TraceRecord, TraceStep

_TIMESTAMP_FORMAT = "%Y%m%dT%H%M%SZ"
_TRACE_ID_SHORT_CODE_LENGTH = 8

MANIFEST_FILENAME = "manifest.json"
PLAN_FILENAME = "plan.json"
TRACE_FILENAME = "trace.json"


def create_run_directory(root: Path, trace_id: str) -> tuple[Path, str]:
    """Create `root/<timestamp>-<trace_id short code>/` and return it
    alongside the ISO-8601 creation timestamp used to name it.

    The directory name alone identifies *when* a run happened and *which*
    trace_id (and therefore which log lines) it corresponds to, without
    opening any file. The caller passes the returned timestamp on to
    `write_manifest()` as `created_at`, so the manifest's notion of
    "created" and the directory's own name can never disagree -- computing
    it again later, after the skill has run, would record completion time
    under a field meaning creation time.
    """
    now = datetime.now(UTC)
    timestamp = now.strftime(_TIMESTAMP_FORMAT)
    short_code = trace_id[:_TRACE_ID_SHORT_CODE_LENGTH]
    run_dir = root / f"{timestamp}-{short_code}"
    run_dir.mkdir(parents=True, exist_ok=False)
    return run_dir, now.isoformat()


def _write_atomic_text(path: Path, content: str) -> None:
    """Write-then-rename so a reader (notably `--resume`'s `read_trace`/
    `read_manifest`) never observes a half-written file if the process
    dies mid-write. The tmp file is created in `path`'s own directory,
    not `/tmp`: `os.replace()` is only atomic within a single filesystem.
    """
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(content, encoding="utf-8")
    os.replace(tmp, path)


def _write_json_atomic(path: Path, payload: object) -> None:
    _write_atomic_text(path, json.dumps(payload, indent=2))


def write_manifest(
    run_dir: Path,
    *,
    trace_id: str,
    tool_version: str,
    settings: Settings,
    input_files: Sequence[InputFile],
    created_at: str,
) -> Path:
    payload = {
        "trace_id": trace_id,
        "tool_version": tool_version,
        "created_at": created_at,
        "config": settings.model_dump(mode="json"),
        "inputs": [input_file_to_json(f) for f in input_files],
    }
    path = run_dir / MANIFEST_FILENAME
    _write_json_atomic(path, payload)
    return path


def plan_step_records(
    plan: ExecutionPlan,
    *,
    rationales: dict[str, str] | None = None,
) -> list[PlanStepRecord]:
    layer_index: dict[str, int] = {}
    for layer_num, layer in enumerate(plan.layers):
        for name in layer:
            layer_index[name] = layer_num
    return [
        PlanStepRecord(
            skill=step.skill,
            requires=step.requires,
            auto_added=step.auto_added,
            layer=layer_index[step.skill],
            rationale=(rationales or {}).get(step.skill),
        )
        for step in plan.steps
    ]


def write_plan(
    run_dir: Path,
    *,
    trace_id: str,
    targets: Sequence[str],
    layers: Sequence[Sequence[str]],
    steps: Sequence[PlanStepRecord],
    thought: str | None = None,
    generation: dict[str, object] | None = None,
) -> Path:
    payload: dict[str, object] = {
        "trace_id": trace_id,
        "targets": list(targets),
        "layers": [list(layer) for layer in layers],
        "steps": [
            {
                "skill": step.skill,
                "requires": list(step.requires),
                "auto_added": step.auto_added,
                "layer": step.layer,
                **({"rationale": step.rationale} if step.rationale is not None else {}),
            }
            for step in steps
        ],
    }
    if thought is not None:
        payload["thought"] = thought
    if generation is not None:
        payload["generation"] = generation
    path = run_dir / PLAN_FILENAME
    _write_json_atomic(path, payload)
    return path


def _trace_step_to_json(step: TraceStep) -> dict[str, object]:
    return {
        "skill": step.skill,
        "status": step.status,
        "backend": step.backend,
        "backend_used": step.backend,
        "duration_s": step.duration_s,
        "cache_hit": step.cache_hit,
        "warnings": list(step.warnings),
        "artifacts": [artifact_to_json(a) for a in step.artifacts],
        "error": dict(step.error) if step.error is not None else None,
        "fingerprint": step.fingerprint,
        "metrics": step.metrics,
        "worker_pid": step.worker_pid,
    }


def write_trace(
    run_dir: Path,
    *,
    trace_id: str,
    steps: Sequence[TraceStep],
    resumed_from: str | None = None,
) -> Path:
    payload = {
        "trace_id": trace_id,
        "resumed_from": resumed_from,
        "steps": [_trace_step_to_json(step) for step in steps],
    }
    path = run_dir / TRACE_FILENAME
    _write_json_atomic(path, payload)
    return path


def _trace_step_from_json(raw: dict[str, Any]) -> TraceStep:
    artifacts = [artifact_from_json(a) for a in raw.get("artifacts") or []]
    error = raw.get("error")
    metrics = raw.get("metrics")
    raw_backend = raw.get("backend_used", raw.get("backend"))
    return TraceStep(
        skill=str(raw["skill"]),
        status=str(raw["status"]),
        backend=str(raw_backend) if raw_backend is not None else None,
        duration_s=float(raw["duration_s"]),
        cache_hit=bool(raw["cache_hit"]),
        warnings=list(raw.get("warnings") or []),
        artifacts=artifacts,
        error=dict(error) if error is not None else None,
        fingerprint=str(raw.get("fingerprint") or ""),
        metrics=dict(metrics) if metrics is not None else None,
        worker_pid=int(raw["worker_pid"]) if raw.get("worker_pid") is not None else None,
    )


def _corrupt_metadata_error(filename: str, run_dir: Path, cause: Exception) -> UserInputError:
    return UserInputError(
        f"{filename} in {run_dir} is corrupt or incomplete ({cause}); "
        "this run directory is not complete enough to use with --resume.",
        cause=cause,
    )


def read_trace(run_dir: Path) -> TraceRecord:
    path = run_dir / TRACE_FILENAME
    if not path.is_file():
        raise UserInputError(
            f"--resume directory has no {TRACE_FILENAME}: {run_dir}. "
            "Pass a run directory produced by a previous `gmxa run`."
        )
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        resumed_from = data.get("resumed_from")
        return TraceRecord(
            trace_id=str(data["trace_id"]),
            steps=[_trace_step_from_json(step) for step in data.get("steps") or []],
            resumed_from=str(resumed_from) if resumed_from is not None else None,
        )
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        raise _corrupt_metadata_error(TRACE_FILENAME, run_dir, exc) from exc


def read_manifest(run_dir: Path) -> ManifestRecord:
    path = run_dir / MANIFEST_FILENAME
    if not path.is_file():
        raise UserInputError(
            f"--resume directory has no {MANIFEST_FILENAME}: {run_dir}. "
            "Pass a run directory produced by a previous `gmxa run`."
        )
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return ManifestRecord(trace_id=str(data["trace_id"]), created_at=str(data["created_at"]))
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        raise _corrupt_metadata_error(MANIFEST_FILENAME, run_dir, exc) from exc


def resolve_resume_directory(resume: Path) -> Path:
    """The existing run directory to continue in -- never create a second one."""
    run_dir = resume.expanduser().resolve()
    if not run_dir.is_dir():
        raise UserInputError(
            f"--resume path is not an existing directory: {resume}. "
            "Pass a run directory produced by a previous `gmxa run`."
        )
    return run_dir


def _generate_interpretation_bounded(
    summaries: Sequence[Any],
    *,
    settings: Settings,
    generate: Any,
    timeout_s: float,
) -> str:
    """Bound a hung `generate` so a completed analysis cannot stall the process.

    `generate`'s own `timeout_s` only applies when the injectable transport
    honours it; a patched or broken transport can sleep forever. A daemon
    thread plus `Event.wait` is the hard wall-clock cap.
    """
    from gmx_agent.llm.interpretation import generate_report_interpretation

    box: list[str | BaseException] = []
    done = threading.Event()

    def _call() -> None:
        try:
            box.append(
                generate_report_interpretation(
                    summaries,
                    settings=settings,
                    generate=generate,
                    timeout_s=timeout_s,
                )
            )
        except BaseException as exc:
            box.append(exc)
        finally:
            done.set()

    threading.Thread(target=_call, daemon=True).start()
    if not done.wait(timeout=timeout_s):
        raise TimeoutError(f"interpretation timed out after {timeout_s}s")
    outcome = box[0]
    if isinstance(outcome, BaseException):
        raise outcome
    return outcome


def build_report_interpretation(
    executions: Sequence[StepExecution],
    *,
    settings: Settings,
) -> ReportInterpretation | None:
    """The optional fifth report section (FR-RPT-4).

    Only already-computed `SkillResult.metrics`/`.warnings` are handed to
    the model (`StepMetricsSummary`) -- never a trajectory/topology path,
    and this function never touches `execution.result.artifacts` or any
    other raw-data reference. `None` here means "no reasoning service", in
    which case `write_report` adds neither a section nor a warning.
    """
    from gmx_agent.llm.availability import is_llm_available
    from gmx_agent.llm.client import generate
    from gmx_agent.llm.interpretation import StepMetricsSummary

    if not is_llm_available(settings):
        return None
    summaries = [
        StepMetricsSummary(
            skill=execution.result.skill,
            metrics=execution.result.metrics,
            warnings=execution.result.warnings,
        )
        for execution in executions
        if execution.result is not None
    ]
    if not summaries:
        return None

    timeout_s = settings.llm_interpretation_timeout_s
    try:
        text = _generate_interpretation_bounded(
            summaries,
            settings=settings,
            generate=generate,
            timeout_s=timeout_s,
        )
    except Exception as exc:
        return ReportInterpretation(warning=f"AI interpretation unavailable: {exc}")
    return ReportInterpretation(text=text)


__all__ = [
    "MANIFEST_FILENAME",
    "PLAN_FILENAME",
    "REPORT_FILENAME",
    "TRACE_FILENAME",
    "ManifestRecord",
    "PlanStepRecord",
    "ReportInterpretation",
    "TraceRecord",
    "TraceStep",
    "build_report_interpretation",
    "create_run_directory",
    "plan_step_records",
    "read_manifest",
    "read_trace",
    "resolve_resume_directory",
    "write_manifest",
    "write_plan",
    "write_report",
    "write_trace",
]
