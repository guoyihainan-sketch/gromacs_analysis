"""`gmxa benchmark` CLI integration: real data table + speedup plot on disk.

Kept fast by using the smallest meaningful worker list (`1,2`) and a single
repeat -- the ticket's own constraint that the benchmark suite must not
noticeably lengthen `uv run pytest`'s runtime, even though real benchmark
usage (more workers, more repeats) is expected to take much longer.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from gmx_agent.cli.main import app

pytest.importorskip("MDAnalysisTests")

runner = CliRunner()


def test_benchmark_writes_data_table_and_speedup_plot(tmp_path: Path) -> None:
    output_dir = tmp_path / "bench-out"

    result = runner.invoke(
        app,
        [
            "benchmark",
            "--skills",
            "rmsd,rmsf",
            "--workers",
            "1,2",
            "--repeats",
            "1",
            "--output-dir",
            str(output_dir),
        ],
    )

    assert result.exit_code == 0, result.output
    results_json = output_dir / "results.json"
    results_csv = output_dir / "results.csv"
    speedup_png = output_dir / "speedup.png"
    report_md = output_dir / "report.md"
    for path in (results_json, results_csv, speedup_png, report_md):
        assert path.is_file(), f"missing benchmark artifact: {path}"
        assert path.stat().st_size > 0

    payload = json.loads(results_json.read_text())
    assert payload["worker_values"] == [1, 2]
    assert payload["environment"]["cpu_count"] >= 1
    assert payload["environment"]["n_frames"] == 98
    assert payload["environment"]["n_atoms"] == 3341
    cross_task_points = payload["dimensions"]["cross_task"]["points"]
    assert len(cross_task_points) == 2
    assert [point["workers"] for point in cross_task_points] == [1, 2]
    assert cross_task_points[0]["speedup"] == pytest.approx(1.0)
    frame_parallel = payload["dimensions"]["frame_parallel"]
    assert frame_parallel is not None
    assert frame_parallel["subject"] == "rmsd"
    assert len(frame_parallel["points"]) == 2

    with results_csv.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    # 2 worker values x 2 dimensions (cross_task, frame_parallel).
    assert len(rows) == 4
    assert {row["dimension"] for row in rows} == {"cross_task", "frame_parallel"}


def test_benchmark_skills_with_dependency_chain_runs_to_completion(tmp_path: Path) -> None:
    """Regression test for ticket 32 item 1: `--skills fel` exercises a
    non-trivial dependency chain (`fel` auto-adds `pca`), which previously
    always failed -- `execute_execution_plan` never received the auto-added
    `pca` step's artifacts/fingerprint, and `core.benchmark` never even
    built `pca`'s params in the first place.
    """
    output_dir = tmp_path / "bench-out"

    result = runner.invoke(
        app,
        [
            "benchmark",
            "--skills",
            "fel",
            "--workers",
            "1,2",
            "--repeats",
            "1",
            "--output-dir",
            str(output_dir),
        ],
    )

    assert result.exit_code == 0, result.output
    payload = json.loads((output_dir / "results.json").read_text())
    cross_task_points = payload["dimensions"]["cross_task"]["points"]
    assert len(cross_task_points) == 2


def test_benchmark_rejects_unknown_skill_name() -> None:
    result = runner.invoke(app, ["benchmark", "--skills", "rmsd,not_a_skill", "--workers", "1"])

    assert result.exit_code != 0
    assert "not_a_skill" in result.output


def test_benchmark_defaults_output_dir_under_benchmarks_not_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    result = runner.invoke(
        app, ["benchmark", "--skills", "rmsd", "--workers", "1", "--repeats", "1"]
    )

    assert result.exit_code == 0, result.output
    children = list((tmp_path / "benchmarks").iterdir())
    assert len(children) == 1
    assert not (tmp_path / "runs").exists()
