"""Render a `BenchmarkReport` to JSON/CSV/PNG/Markdown. Matplotlib stays here."""

from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import matplotlib.pyplot as plt

import gmx_agent.core.plotting as _plotting  # sets Agg before pyplot is used
from gmx_agent.core.benchmark import BenchmarkReport, DimensionResult

_ = _plotting


@dataclass(frozen=True)
class BenchmarkArtifacts:
    output_dir: Path
    results_json: Path
    results_csv: Path
    speedup_png: Path
    report_md: Path


def _dimension_to_json(result: DimensionResult) -> dict[str, Any]:
    return {
        "subject": result.subject,
        "points": [
            {
                "workers": point.workers,
                "duration_s": point.duration_s,
                "speedup": point.speedup,
                "samples_s": list(point.samples_s),
            }
            for point in result.points
        ],
    }


def _report_to_json(report: BenchmarkReport) -> dict[str, Any]:
    return {
        "created_at": report.created_at,
        "statistic": report.statistic,
        "repeats": report.repeats,
        "worker_values": list(report.worker_values),
        "environment": report.environment.as_dict(),
        "dimensions": {
            "cross_task": _dimension_to_json(report.cross_task),
            "frame_parallel": (
                _dimension_to_json(report.frame_parallel)
                if report.frame_parallel is not None
                else None
            ),
        },
    }


_CSV_HEADER = ["dimension", "subject", "workers", "duration_s", "speedup"]


def _dimension_to_csv_rows(result: DimensionResult) -> list[list[Any]]:
    return [
        [result.label, result.subject, point.workers, point.duration_s, point.speedup]
        for point in result.points
    ]


def _write_results_csv(report: BenchmarkReport, path: Path) -> None:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(_CSV_HEADER)
    writer.writerows(_dimension_to_csv_rows(report.cross_task))
    if report.frame_parallel is not None:
        writer.writerows(_dimension_to_csv_rows(report.frame_parallel))
    path.write_text(buffer.getvalue(), encoding="utf-8")


def _plot_speedup(report: BenchmarkReport) -> Any:
    figure, axis = plt.subplots(figsize=(6, 5))
    ideal = list(report.worker_values)
    axis.plot(ideal, ideal, linestyle="--", color="gray", label="ideal linear (y=x)")
    axis.plot(
        [point.workers for point in report.cross_task.points],
        [point.speedup for point in report.cross_task.points],
        marker="o",
        color="steelblue",
        label=f"cross-task ({report.cross_task.subject})",
    )
    if report.frame_parallel is not None:
        axis.plot(
            [point.workers for point in report.frame_parallel.points],
            [point.speedup for point in report.frame_parallel.points],
            marker="s",
            color="coral",
            label=f"frame-parallel ({report.frame_parallel.subject})",
        )
    axis.set_xlabel("workers")
    axis.set_ylabel(f"speedup (relative to workers={ideal[0]})")
    axis.set_title("gmx-agent parallel speedup")
    axis.legend()
    figure.tight_layout()
    return figure


def _dimension_to_markdown_table(result: DimensionResult) -> str:
    lines = ["| workers | duration_s | speedup |", "|---|---|---|"]
    for point in result.points:
        lines.append(f"| {point.workers} | {point.duration_s:.4f} | {point.speedup:.3f} |")
    return "\n".join(lines)


def _or_unknown(value: int | None) -> str:
    return str(value) if value is not None else "unknown"


def _write_report_md(report: BenchmarkReport, path: Path, *, speedup_png_name: str) -> None:
    env = report.environment
    lines = [
        "# gmx-agent parallel speedup benchmark",
        "",
        f"Generated: {report.created_at} · statistic: {report.statistic} of "
        f"{report.repeats} repeats per data point.",
        "",
        "## Environment",
        "",
        f"- CPU cores (`os.cpu_count()`): {_or_unknown(env.cpu_count)}",
        f"- Memory: {_or_unknown(env.memory_bytes)} bytes",
        f"- Demo trajectory frames: {_or_unknown(env.n_frames)}",
        f"- Demo trajectory atoms: {_or_unknown(env.n_atoms)}",
        "",
        f"## Cross-task parallelism ({report.cross_task.subject})",
        "",
        _dimension_to_markdown_table(report.cross_task),
        "",
    ]
    if report.frame_parallel is not None:
        lines += [
            f"## Frame-level parallelism ({report.frame_parallel.subject})",
            "",
            _dimension_to_markdown_table(report.frame_parallel),
            "",
        ]
    lines += [f"![speedup curve]({speedup_png_name})", ""]
    path.write_text("\n".join(lines), encoding="utf-8")


def write_benchmark_outputs(report: BenchmarkReport, output_dir: Path) -> BenchmarkArtifacts:
    output_dir.mkdir(parents=True, exist_ok=True)

    results_json = output_dir / "results.json"
    results_json.write_text(json.dumps(_report_to_json(report), indent=2), encoding="utf-8")

    results_csv = output_dir / "results.csv"
    _write_results_csv(report, results_csv)

    speedup_png = output_dir / "speedup.png"
    figure = _plot_speedup(report)
    figure.savefig(speedup_png, dpi=150, bbox_inches="tight")
    plt.close(figure)

    report_md = output_dir / "report.md"
    _write_report_md(report, report_md, speedup_png_name=speedup_png.name)

    return BenchmarkArtifacts(
        output_dir=output_dir,
        results_json=results_json,
        results_csv=results_csv,
        speedup_png=speedup_png,
        report_md=report_md,
    )
