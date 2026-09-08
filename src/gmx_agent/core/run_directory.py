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
- `report.md` -- the human-readable summary (ticket 19): a metrics table,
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
erasing the evidence that a run was attempted. This matters for ticket 06's
`--resume`: a directory must never be ambiguous between "the skill failed"
and "the process was interrupted before it could write anything".
"""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from gmx_agent.config.settings import Settings
from gmx_agent.core.artifact import Artifact, InputFile
from gmx_agent.core.errors import UserInputError
from gmx_agent.core.orchestrator import StepExecution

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


def _input_file_to_json(input_file: InputFile) -> dict[str, object]:
    payload: dict[str, object] = {
        "path": str(input_file.path),
        "size_bytes": input_file.size_bytes,
        "mtime_ns": input_file.mtime_ns,
    }
    if input_file.content_sha256 is not None:
        payload["content_sha256"] = input_file.content_sha256
    return payload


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
    _write_json_atomic(path, payload)
    return path


@dataclass(frozen=True)
class PlanStepRecord:
    skill: str
    requires: tuple[str, ...]
    auto_added: bool
    layer: int
    rationale: str | None = None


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
    # Step fingerprint for cache invalidation (FR-ART-3). Not Artifact.fingerprint.
    fingerprint: str = ""
    # Serialized SkillResult.metrics so --resume can reprint a skipped step
    # without re-entering the skill.
    metrics: dict[str, dict[str, object]] | None = None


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
        "fingerprint": step.fingerprint,
        "metrics": step.metrics,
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


def _artifact_from_json(raw: dict[str, Any]) -> Artifact:
    return Artifact(
        kind=str(raw["kind"]),
        path=Path(str(raw["path"])),
        producer=str(raw["producer"]),
        units=raw["units"] if raw.get("units") is None else str(raw["units"]),
        meta=dict(raw.get("meta") or {}),
        fingerprint=str(raw["fingerprint"]),
    )


def _trace_step_from_json(raw: dict[str, Any]) -> TraceStep:
    artifacts = [_artifact_from_json(a) for a in raw.get("artifacts") or []]
    error = raw.get("error")
    metrics = raw.get("metrics")
    return TraceStep(
        skill=str(raw["skill"]),
        status=str(raw["status"]),
        backend=str(raw["backend"]),
        duration_s=float(raw["duration_s"]),
        cache_hit=bool(raw["cache_hit"]),
        warnings=list(raw.get("warnings") or []),
        artifacts=artifacts,
        error=dict(error) if error is not None else None,
        fingerprint=str(raw.get("fingerprint") or ""),
        metrics=dict(metrics) if metrics is not None else None,
    )


@dataclass(frozen=True)
class TraceRecord:
    trace_id: str
    steps: list[TraceStep]
    resumed_from: str | None = None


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


@dataclass(frozen=True)
class ManifestRecord:
    trace_id: str
    created_at: str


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


def _escape_md_cell(text: str) -> str:
    """Keep arbitrary skill-produced strings (warnings, TEXT metrics) from
    breaking a Markdown table's column structure."""
    return text.replace("|", "\\|").replace("\n", " ")


def _render_metric_value(value: object, kind: str) -> str:
    """Mirror `core.skill.Metric.render()` without importing it: at report
    time we only have the JSON-serialized `{value, unit, kind}` dict written
    into `TraceStep.metrics` (see `core.run_serialization.metrics_to_json`), not the
    original `Metric` instance.
    """
    if kind == "text":
        return str(value)
    if kind == "boolean":
        return "yes" if value else "no"
    numeric = float(value) if isinstance(value, (int, float)) else 0.0
    if kind == "count":
        return str(int(numeric))
    return f"{numeric:.6f}"


def _metrics_table_row(step_skill: str, name: str, item: dict[str, object]) -> str:
    kind = str(item.get("kind") or "float")
    value = _render_metric_value(item.get("value"), kind)
    unit = str(item.get("unit") or "")
    cells = (step_skill, name, value, unit)
    return "| " + " | ".join(_escape_md_cell(cell) for cell in cells) + " |"


def _metrics_table_lines(steps: Sequence[TraceStep]) -> list[str]:
    rows = [
        _metrics_table_row(step.skill, name, item)
        for step in steps
        for name, item in (step.metrics or {}).items()
    ]
    if not rows:
        return ["_No metrics were recorded for this run._"]
    return ["| Skill | Metric | Value | Unit |", "| --- | --- | --- | --- |", *rows]


def _plots_section_lines(steps: Sequence[TraceStep]) -> list[str]:
    lines: list[str] = []
    for step in steps:
        for artifact in step.artifacts:
            if artifact.kind != "plot":
                continue
            # Relative path (Artifact.path is already relative to run_dir) so
            # the report still renders after the whole run directory is
            # moved elsewhere -- see checklist item 2.
            lines.append(f"### {step.skill}")
            lines.append(f"![{step.skill} plot]({artifact.path.as_posix()})")
            lines.append("")
    if not lines:
        return ["_No plots were produced for this run._"]
    return lines


def _execution_metadata_lines(
    trace_id: str, resumed_from: str | None, steps: Sequence[TraceStep]
) -> list[str]:
    lines = [f"- trace_id: `{trace_id}`"]
    if resumed_from is not None:
        lines.append(f"- resumed_from: `{resumed_from}`")
    lines.append("")
    lines.append("| Skill | Status | Backend | Duration (s) | Cache hit |")
    lines.append("| --- | --- | --- | --- | --- |")
    for step in steps:
        cache_note = "yes" if step.cache_hit else "no"
        lines.append(
            f"| {_escape_md_cell(step.skill)} | {_escape_md_cell(step.status)} | "
            f"{_escape_md_cell(step.backend)} | {step.duration_s:.6f} | {cache_note} |"
        )
    return lines


def _warnings_lines(
    steps: Sequence[TraceStep], interpretation: ReportInterpretation | None = None
) -> list[str]:
    lines = [
        f"- **{_escape_md_cell(step.skill)}**: {_escape_md_cell(warning)}"
        for step in steps
        for warning in step.warnings
    ]
    if interpretation is not None and interpretation.warning:
        # A failed/timed-out model call is reported here rather than
        # attributed to a skill's own TraceStep.warnings -- it didn't come
        # from that skill's computation, and folding it in there would give
        # `trace.json` a warning no skill actually produced.
        lines.append(f"- **interpretation**: {_escape_md_cell(interpretation.warning)}")
    if not lines:
        return ["_No warnings were produced during this run._"]
    return lines


_AI_GENERATED_BEGIN = "<!-- AI-GENERATED -->"
_AI_GENERATED_END = "<!-- /AI-GENERATED -->"
_AI_GENERATED_DISCLAIMER = (
    "**AI-generated interpretation \u2014 for reference only, not a scientific conclusion.**"
)


def _interpretation_section_lines(text: str) -> list[str]:
    """Wrap model narrative text in both an HTML-comment sentinel pair (so
    tooling can programmatically locate the AI-generated span) and a
    Markdown blockquote (so it renders visually offset from the
    deterministic sections around it) -- belt and suspenders for "a reader
    can tell at a glance which part is generated".
    """
    body_lines = text.strip().splitlines() or [""]
    quoted = [f"> {_AI_GENERATED_DISCLAIMER}", ">"]
    quoted += [f"> {line}" if line else ">" for line in body_lines]
    return [_AI_GENERATED_BEGIN, *quoted, _AI_GENERATED_END]


@dataclass(frozen=True)
class ReportInterpretation:
    """The model-generated narrative to fold into `report.md`, or the
    reason it's missing. Exactly one of `text`/`warning` is expected to be
    set by callers; `None` (the `write_report` default) means "no reasoning
    service was available", which adds neither a section nor a warning.
    """

    text: str | None = None
    warning: str | None = None


def write_report(
    run_dir: Path,
    *,
    trace_id: str,
    steps: Sequence[TraceStep],
    resumed_from: str | None = None,
    interpretation: ReportInterpretation | None = None,
) -> Path:
    """The human-readable summary of one execution (FR-RPT-3/FR-RPT-4).

    Every number in the first four sections comes from `TraceStep`/
    `Artifact` records already written to `trace.json` -- this function
    formats them, it does not recompute or reinterpret them, so report
    values and `trace.json` values can never disagree, and this module
    itself never calls an LLM (see `core.run_directory.build_report_interpretation`
    for the one call site, gated on `is_llm_available()`).

    `interpretation` (ticket 26, optional, additive) is a fifth
    "Interpretation" section appended after the existing four -- it never
    reorders or edits them. When a reasoning service produced narrative
    text, that section is wrapped in an explicit AI-generated marker block
    (`_interpretation_section_lines`) so a reader can never mistake it for
    one of the deterministic sections above. When there is no reasoning
    service (`interpretation is None`), no section and no empty marker
    block are added. When a reasoning service was available but the call
    itself failed or timed out (`interpretation.warning` set), the report
    still generates fully -- it just folds one extra line into the existing
    Warnings section instead of adding a fifth section for text that
    doesn't exist.
    """
    lines: list[str] = ["# Run Report", "", "## Metrics", ""]
    lines += _metrics_table_lines(steps)
    lines += ["", "## Plots", ""]
    lines += _plots_section_lines(steps)
    lines += ["", "## Execution metadata", ""]
    lines += _execution_metadata_lines(trace_id, resumed_from, steps)
    lines += ["", "## Warnings", ""]
    lines += _warnings_lines(steps, interpretation)
    if interpretation is not None and interpretation.text:
        lines += ["", "## Interpretation", ""]
        lines += _interpretation_section_lines(interpretation.text)
    content = "\n".join(lines) + "\n"
    path = run_dir / REPORT_FILENAME
    _write_atomic_text(path, content)
    return path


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
    """The optional fifth report section (ticket 26, FR-RPT-4).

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
    "read_manifest",
    "read_trace",
    "resolve_resume_directory",
    "write_manifest",
    "write_plan",
    "write_report",
    "write_trace",
]
