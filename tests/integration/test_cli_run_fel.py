"""CLI integration: ``gmxa run fel`` with dependency auto-completion."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from gmx_agent.cli.main import app
from gmx_agent.skills.pca.skill import PcaSkill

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
    assert "min_free_energy_kj_mol" not in result.stdout
    assert "max_free_energy_kj_mol:" in result.stdout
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


def test_resume_reruns_fel_when_only_upstream_pca_params_change(tmp_path: Path) -> None:
    """fel's own params/inputs are unchanged across the two runs; only pca's
    `n_components` (which fel does not have and does not forward) changes.
    pca must recompute (its own params changed) and fel, which consumes
    pca's output artifact, must NOT be served from cache -- the step
    fingerprint has to fold pca's fingerprint into fel's, or fel gets a
    false cache hit on stale data (the batch-review fel/pca bug).
    """
    first = runner.invoke(app, ["run", "pca", "fel", "--demo"])
    assert first.exit_code == 0, first.output
    run_dir = _single_run_directory(tmp_path / "runs")
    first_trace = json.loads((run_dir / "trace.json").read_text())
    fel_fp_first = next(s["fingerprint"] for s in first_trace["steps"] if s["skill"] == "fel")

    second = runner.invoke(
        app,
        ["run", "pca", "fel", "--demo", "--n-components", "3", "--resume", str(run_dir)],
    )
    assert second.exit_code == 0, second.output

    second_trace = json.loads((run_dir / "trace.json").read_text())
    pca_step = next(s for s in second_trace["steps"] if s["skill"] == "pca")
    fel_step = next(s for s in second_trace["steps"] if s["skill"] == "fel")

    assert pca_step["cache_hit"] is False
    assert fel_step["cache_hit"] is False
    assert fel_step["status"] == "ok"
    assert fel_step["fingerprint"] != fel_fp_first


def test_run_rmsd_fel_demo_writes_fel_grid(tmp_path: Path) -> None:
    """Layer 0 (rmsd + pca) uses the process pool; layer 1 (fel) runs
    in-process. Those two paths must share one artifact accumulator or
    fel cannot see pca_projection."""
    result = runner.invoke(app, ["run", "rmsd", "fel", "--demo"])
    assert result.exit_code == 0, result.output
    run_dir = _single_run_directory(tmp_path / "runs")
    assert (run_dir / "artifacts" / "fel" / "free_energy_grid.json").exists()


def test_resume_rmsd_fel_demo_writes_fel_grid(tmp_path: Path) -> None:
    first = runner.invoke(app, ["run", "rmsd", "fel", "--demo"])
    assert first.exit_code == 0, first.output
    run_dir = _single_run_directory(tmp_path / "runs")

    second = runner.invoke(app, ["run", "rmsd", "fel", "--demo", "--resume", str(run_dir)])
    assert second.exit_code == 0, second.output
    assert (run_dir / "artifacts" / "fel" / "free_energy_grid.json").exists()


def test_run_rmsd_rmsf_demo_still_independent(tmp_path: Path) -> None:
    result = runner.invoke(app, ["run", "rmsd", "rmsf", "--demo"])
    assert result.exit_code == 0
    assert "rmsd_mean" in result.stdout
    assert "rmsf_mean" in result.stdout

    run_dir = _single_run_directory(tmp_path / "runs")
    plan = json.loads((run_dir / "plan.json").read_text())
    assert plan["layers"] == [["rmsd", "rmsf"]]
