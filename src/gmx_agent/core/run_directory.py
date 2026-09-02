"""The run directory: `gmxa run <skill>`'s durable, diffable trace of one
invocation. Turns ticket 03's stdout-only result into four on-disk metadata
files a user can inspect, or diff against another run directory, after the
process has exited (FR-ART-1/2).

- `manifest.json` -- inputs and config snapshot: trace_id, tool version, the
  absolute path and identity of every input file the run consumed.
- `plan.json` -- the execution plan (just the skills to run; the DAG that
  auto-completes dependencies is ticket 08's).
- `trace.json` -- what actually happened: per-step duration, backend,
  cache hit, warnings, and the artifacts produced.
- `report.md` -- a placeholder; the real human-readable summary is ticket
  19's.

Only `gmxa run <skill>` creates one of these; the still-unimplemented
`plan`/`chat`/`skills`/`benchmark`/`config` commands do not.

**Invariant: a run directory exists if and only if the skill was actually
about to run.** A failure during parameter validation, backend resolution,
or capability checking happens before `create_run_directory()` is called and
therefore creates nothing on disk. A failure *after* the directory exists
(inside the skill itself) does not delete it or leave it half-written --
the caller (`cli/run.py`) still writes all four metadata files, recording
the failure in `trace.json`'s step `status`/`error` fields rather than
erasing the evidence that a run was attempted. This matters for ticket 06's
`--resume`: a directory must never be ambiguous between "the skill failed"
and "the process was interrupted before it could write anything".
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from gmx_agent.config.settings import Settings
from gmx_agent.core.artifact import Artifact, InputFile

_TIMESTAMP_FORMAT = "%Y%m%dT%H%M%SZ"
_TRACE_ID_SHORT_CODE_LENGTH = 8

MANIFEST_FILENAME = "manifest.json"
PLAN_FILENAME = "plan.json"
TRACE_FILENAME = "trace.json"
REPORT_FILENAME = "report.md"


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


def _input_file_to_json(input_file: InputFile) -> dict[str, object]:
    return {
        "path": str(input_file.path),
        "size_bytes": input_file.size_bytes,
        "mtime_ns": input_file.mtime_ns,
    }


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
        "inputs": [_input_file_to_json(f) for f in input_files],
    }
    path = run_dir / MANIFEST_FILENAME
    path.write_text(json.dumps(payload, indent=2))
    return path


def write_plan(run_dir: Path, *, trace_id: str, skill_names: Sequence[str]) -> Path:
    payload = {
        "trace_id": trace_id,
        "steps": [{"skill": name} for name in skill_names],
    }
    path = run_dir / PLAN_FILENAME
    path.write_text(json.dumps(payload, indent=2))
    return path


@dataclass(frozen=True)
class TraceStep:
    skill: str
    status: str
    backend: str
    duration_s: float
    cache_hit: bool
    warnings: list[str]
    artifacts: list[Artifact]
    # Populated only when status is SkillStatus.FAILED.value, via classify()
    # in core/errors.py. Deliberately a dedicated field, not folded into
    # `warnings`: ticket 19 renders warnings as their own report section, and
    # conflating an error with a warning would corrupt it.
    error: dict[str, str] | None = None


def _artifact_to_json(artifact: Artifact) -> dict[str, object]:
    return {
        "kind": artifact.kind,
        "path": str(artifact.path),
        "producer": artifact.producer,
        "units": artifact.units,
        "meta": artifact.meta,
        "fingerprint": artifact.fingerprint,
    }


def _trace_step_to_json(step: TraceStep) -> dict[str, object]:
    return {
        "skill": step.skill,
        "status": step.status,
        "backend": step.backend,
        "duration_s": step.duration_s,
        "cache_hit": step.cache_hit,
        "warnings": list(step.warnings),
        "artifacts": [_artifact_to_json(a) for a in step.artifacts],
        "error": dict(step.error) if step.error is not None else None,
    }


def write_trace(run_dir: Path, *, trace_id: str, steps: Sequence[TraceStep]) -> Path:
    payload = {
        "trace_id": trace_id,
        "steps": [_trace_step_to_json(step) for step in steps],
    }
    path = run_dir / TRACE_FILENAME
    path.write_text(json.dumps(payload, indent=2))
    return path


def write_report_placeholder(run_dir: Path, *, trace_id: str) -> Path:
    content = (
        "# Run Report\n\n"
        f"trace_id: `{trace_id}`\n\n"
        "Summary report generation is not implemented yet (see ticket 19).\n"
    )
    path = run_dir / REPORT_FILENAME
    path.write_text(content)
    return path


__all__ = [
    "MANIFEST_FILENAME",
    "PLAN_FILENAME",
    "REPORT_FILENAME",
    "TRACE_FILENAME",
    "TraceStep",
    "create_run_directory",
    "write_manifest",
    "write_plan",
    "write_report_placeholder",
    "write_trace",
]
