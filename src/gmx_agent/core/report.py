"""Markdown run report. Formats `TraceStep` records; does not recompute them."""

from __future__ import annotations

import os
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from gmx_agent.core.artifact import contained_artifact_path
from gmx_agent.core.run_serialization import metrics_from_json
from gmx_agent.core.trace_schema import TraceStep

REPORT_FILENAME = "report.md"
IN_SKILL_BACKEND_LABEL = "n/a — computed in-skill"
_OUTSIDE_RUN_DIR_OMITTED = "outside run_dir, omitted"


def write_atomic_text(path: Path, content: str) -> None:
    """Write-then-rename so a reader never observes a half-written file if
    the process dies mid-write. The tmp file is created in `path`'s own
    directory, not `/tmp`: `os.replace()` is only atomic within a single
    filesystem.
    """
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(content, encoding="utf-8")
    os.replace(tmp, path)


def _escape_md_cell(text: str) -> str:
    """Keep arbitrary skill-produced strings (warnings, TEXT metrics) from
    breaking a Markdown table's column structure."""
    return text.replace("|", "\\|").replace("\n", " ")


def _metrics_table_row(step_skill: str, name: str, item: dict[str, object]) -> str:
    metric = metrics_from_json({name: item})[name]
    cells = (step_skill, name, metric.render(), metric.unit)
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


def _plot_src(run_dir: Path, artifact_path: Path) -> str | None:
    contained = contained_artifact_path(run_dir, artifact_path)
    if contained is None:
        return None
    return contained.relative_to(run_dir).as_posix()


def _plots_section_lines(run_dir: Path, steps: Sequence[TraceStep]) -> list[str]:
    lines: list[str] = []
    for step in steps:
        for artifact in step.artifacts:
            if artifact.kind != "plot":
                continue
            lines.append(f"### {step.skill}")
            src = _plot_src(run_dir, artifact.path)
            if src is None:
                lines.append(f"_{_OUTSIDE_RUN_DIR_OMITTED}_")
            else:
                lines.append(f"![{step.skill} plot]({src})")
            lines.append("")
    if not lines:
        return ["_No plots were produced for this run._"]
    return lines


def _backend_cell(step: TraceStep) -> str:
    if step.backend is None:
        return IN_SKILL_BACKEND_LABEL
    return step.backend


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
            f"{_escape_md_cell(_backend_cell(step))} | {step.duration_s:.6f} | {cache_note} |"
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

    Plot image targets are paths contained in ``run_dir``. A recorded
    absolute path or ``..`` escape is replaced with
    ``outside run_dir, omitted`` rather than copied into the Markdown.
    """
    lines: list[str] = ["# Run Report", "", "## Metrics", ""]
    lines += _metrics_table_lines(steps)
    lines += ["", "## Plots", ""]
    lines += _plots_section_lines(run_dir, steps)
    lines += ["", "## Execution metadata", ""]
    lines += _execution_metadata_lines(trace_id, resumed_from, steps)
    lines += ["", "## Warnings", ""]
    lines += _warnings_lines(steps, interpretation)
    if interpretation is not None and interpretation.text:
        lines += ["", "## Interpretation", ""]
        lines += _interpretation_section_lines(interpretation.text)
    content = "\n".join(lines) + "\n"
    path = run_dir / REPORT_FILENAME
    write_atomic_text(path, content)
    return path
