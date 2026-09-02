"""CLI integration: ``gmxa run fel`` with dependency auto-completion."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from gmx_agent.cli.main import app
from gmx_agent.skills.pca import PcaSkill

pytest.importorskip("MDAnalysisTests")

runner = CliRunner()


@pytest.fixture(autouse=True)
def _run_root_under_tmp_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GMXA_RUN_ROOT", str(tmp_path / "runs"))


def _single_run_directory(run_root: Path) -> Path:
    children = [p for p in run_root.iterdir() if p.is_dir()]
    assert len(children) == 1
    return children[0]


def test_run_fel_demo_auto_runs_pca_first_and_succeeds(tmp_path: Path) -> None:
    result = runner.invoke(app, ["run", "fel", "--demo"])
    assert result.exit_code == 0, result.output
    assert "pca" in result.stdout
    assert "fel" in result.stdout
    assert "n_basins:" in result.stdout
    assert "min_free_energy_kj_mol: 0.000000 kJ/mol" in result.stdout
    assert "pca_projection" not in result.stdout.lower() or "UserInputError" not in result.stdout

    run_dir = _single_run_directory(tmp_path / "runs")
    plan = json.loads((run_dir / "plan.json").read_text())
    assert plan["targets"] == ["fel"]
    assert plan["layers"] == [["pca"], ["fel"]]
    skills_in_order = [step["skill"] for step in plan["steps"]]
    assert skills_in_order == ["pca", "fel"]
    assert plan["steps"][0]["auto_added"] is True
    assert plan["steps"][1]["auto_added"] is False

    grid_path = run_dir / "artifacts" / "fel" / "free_energy_grid.json"
    assert grid_path.exists()
    grid = json.loads(grid_path.read_text())
    assert grid["n_basins"] >= 1
    assert any(v is None for row in grid["free_energy_kj_mol"] for v in row)


def test_run_fel_demo_runs_pca_only_once(tmp_path: Path) -> None:
    call_count = 0
    original_run = PcaSkill.run

    def _counting_run(self, ctx, params):  # type: ignore[no-untyped-def]
        nonlocal call_count
        call_count += 1
        return original_run(self, ctx, params)

    with patch.object(PcaSkill, "run", _counting_run):
        result = runner.invoke(app, ["run", "fel", "--demo"])

    assert result.exit_code == 0, result.output
    assert call_count == 1


def test_run_rmsd_rmsf_demo_still_independent(tmp_path: Path) -> None:
    result = runner.invoke(app, ["run", "rmsd", "rmsf", "--demo"])
    assert result.exit_code == 0
    assert "rmsd_mean" in result.stdout
    assert "rmsf_mean" in result.stdout

    run_dir = _single_run_directory(tmp_path / "runs")
    plan = json.loads((run_dir / "plan.json").read_text())
    assert plan["layers"] == [["rmsd", "rmsf"]]
