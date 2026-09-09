"""Multi-skill CLI integration: ``gmxa run rmsd rmsf``."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from gmx_agent.cli.main import app

runner = CliRunner()


@pytest.fixture(autouse=True)
def _run_root_under_tmp_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GMXA_RUN_ROOT", str(tmp_path / "runs"))


def _single_run_directory(run_root: Path) -> Path:
    children = [p for p in run_root.iterdir() if p.is_dir()]
    assert len(children) == 1
    return children[0]


def test_run_rmsd_rmsf_demo_uses_two_worker_pids(tmp_path: Path) -> None:
    result = runner.invoke(app, ["run", "rmsd", "rmsf", "--demo"])
    assert result.exit_code == 0
    assert "rmsd_mean" in result.stdout
    assert "rmsf_mean" in result.stdout

    run_dir = _single_run_directory(tmp_path / "runs")
    trace = json.loads((run_dir / "trace.json").read_text(encoding="utf-8"))
    pids = {step.get("worker_pid") for step in trace["steps"] if step["skill"] in {"rmsd", "rmsf"}}
    assert None not in pids
    assert len(pids) == 2


def test_run_multi_writes_execution_plan_with_layers(tmp_path: Path) -> None:
    result = runner.invoke(app, ["run", "rmsd", "rmsf", "--demo"])
    assert result.exit_code == 0

    run_dir = _single_run_directory(tmp_path / "runs")
    plan = json.loads((run_dir / "plan.json").read_text())

    assert plan["targets"] == ["rmsd", "rmsf"]
    assert plan["layers"] == [["rmsd", "rmsf"]]
    assert {step["skill"] for step in plan["steps"]} == {"rmsd", "rmsf"}


def test_run_rmsd_demo_regression_anchor() -> None:
    result = runner.invoke(app, ["run", "rmsd", "--demo"])
    assert result.exit_code == 0
    assert "rmsd_mean: 0.437884 nm" in result.stdout
    assert "rmsd_max: 0.683341 nm" in result.stdout
    assert "rmsd_min: 0.000000 nm" in result.stdout
    assert "rmsd_std: 0.203347 nm" in result.stdout
    assert "n_frames: 98" in result.stdout
    assert "converged: no" in result.stdout


def test_run_rmsf_demo_regression_anchor() -> None:
    result = runner.invoke(app, ["run", "rmsf", "--demo"])
    assert result.exit_code == 0
    assert "n_residues: 214" in result.stdout
    assert "rmsf_mean: 0.190457 nm" in result.stdout
    assert "rmsf_max: 0.573435 nm" in result.stdout
    assert "rmsf_min: 0.038571 nm" in result.stdout
    assert "rmsf_std: 0.131096 nm" in result.stdout
    assert "flexible_regions: 33-58, 124-133, 140-158" in result.stdout


def test_run_rmsd_rmsf_rejects_mode_owned_by_other_skill() -> None:
    result = runner.invoke(app, ["run", "rmsd", "rmsf", "--demo", "--mode", "termini"])

    assert result.exit_code == 1, result.output
    assert "mode" in result.output.lower()
    assert "Traceback" not in result.output


def test_run_rmsd_accepts_owned_selection_on_multi_run() -> None:
    result = runner.invoke(
        app,
        ["run", "rmsd", "rmsf", "--demo", "--selection", "protein and name CA"],
    )

    assert result.exit_code == 0, result.output
    assert "rmsd_mean" in result.stdout
    assert "rmsf_mean" in result.stdout
