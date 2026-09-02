"""Integration seam: after one `gmxa run rmsd --demo` invocation, the run
directory holds all four metadata files, each parsable (JSON or Markdown),
and the input snapshot names the trace_id -- see ticket 04's checklist.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from gmx_agent.cli.main import app

pytest.importorskip("MDAnalysisTests")

runner = CliRunner()


@pytest.fixture(autouse=True)
def _run_root_under_tmp_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GMXA_RUN_ROOT", str(tmp_path / "runs"))


def _single_run_directory(run_root: Path) -> Path:
    children = list(run_root.iterdir())
    assert len(children) == 1
    return children[0]


def test_one_run_leaves_all_four_metadata_files_present_and_parsable(tmp_path: Path) -> None:
    result = runner.invoke(app, ["run", "rmsd", "--demo"])
    assert result.exit_code == 0

    run_dir = _single_run_directory(tmp_path / "runs")

    manifest = json.loads((run_dir / "manifest.json").read_text())
    plan = json.loads((run_dir / "plan.json").read_text())
    trace = json.loads((run_dir / "trace.json").read_text())
    report = (run_dir / "report.md").read_text()

    assert isinstance(manifest, dict)
    assert isinstance(plan, dict)
    assert isinstance(trace, dict)
    assert report  # non-empty markdown


def test_manifest_records_trace_id_tool_version_and_absolute_input_paths(
    tmp_path: Path,
) -> None:
    result = runner.invoke(app, ["run", "rmsd", "--demo"])
    assert result.exit_code == 0

    run_dir = _single_run_directory(tmp_path / "runs")
    manifest = json.loads((run_dir / "manifest.json").read_text())

    assert manifest["trace_id"]
    assert manifest["tool_version"]
    assert len(manifest["inputs"]) == 2
    for input_entry in manifest["inputs"]:
        assert Path(input_entry["path"]).is_absolute()
        assert input_entry["size_bytes"] > 0


def test_trace_records_the_produced_timeseries_artifact(tmp_path: Path) -> None:
    result = runner.invoke(app, ["run", "rmsd", "--demo"])
    assert result.exit_code == 0

    run_dir = _single_run_directory(tmp_path / "runs")
    trace = json.loads((run_dir / "trace.json").read_text())

    step = trace["steps"][0]
    assert step["skill"] == "rmsd"
    assert step["backend"] == "mdanalysis"
    artifact = step["artifacts"][0]
    assert artifact["kind"] == "timeseries"
    assert artifact["producer"] == "rmsd"
    assert (run_dir / artifact["path"]).exists()


def test_run_dir_path_is_printed_to_stdout(tmp_path: Path) -> None:
    result = runner.invoke(app, ["run", "rmsd", "--demo"])
    assert result.exit_code == 0

    run_dir = _single_run_directory(tmp_path / "runs")
    assert str(run_dir) in result.stdout


def test_trace_id_is_consistent_across_all_four_files(tmp_path: Path) -> None:
    result = runner.invoke(app, ["run", "rmsd", "--demo"])
    assert result.exit_code == 0

    run_dir = _single_run_directory(tmp_path / "runs")
    manifest = json.loads((run_dir / "manifest.json").read_text())
    plan = json.loads((run_dir / "plan.json").read_text())
    trace = json.loads((run_dir / "trace.json").read_text())
    report = (run_dir / "report.md").read_text()

    trace_id = manifest["trace_id"]
    assert trace_id
    assert plan["trace_id"] == trace_id
    assert trace["trace_id"] == trace_id
    assert trace_id in report


def test_failed_run_still_leaves_all_four_metadata_files_with_failed_step(
    tmp_path: Path,
) -> None:
    result = runner.invoke(
        app,
        [
            "run",
            "rmsd",
            "--trajectory",
            str(tmp_path / "missing.xtc"),
            "--topology",
            str(tmp_path / "missing.psf"),
        ],
    )
    assert result.exit_code != 0

    run_dir = _single_run_directory(tmp_path / "runs")

    manifest = json.loads((run_dir / "manifest.json").read_text())
    plan = json.loads((run_dir / "plan.json").read_text())
    trace = json.loads((run_dir / "trace.json").read_text())
    report = (run_dir / "report.md").read_text()

    assert isinstance(manifest, dict)
    assert isinstance(plan, dict)
    assert isinstance(trace, dict)
    assert report  # non-empty markdown

    step = trace["steps"][0]
    assert step["status"] == "failed"
    assert step["artifacts"] == []
    assert step["error"]["type"]
    assert step["error"]["message"]
