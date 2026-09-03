"""Integration: ``gmxa plan --from-file`` dry-run and execution."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from gmx_agent.cli.main import app

pytest.importorskip("MDAnalysisTests")

runner = CliRunner()


@pytest.fixture(autouse=True)
def _run_root_under_tmp_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GMXA_RUN_ROOT", str(tmp_path / "runs"))


def _write_plan_file(
    tmp_path: Path, *, steps: list[dict[str, object]], thought: str = "test"
) -> Path:
    payload = {
        "trajectory": "traj.dcd",
        "topology": "topo.psf",
        "thought": thought,
        "steps": steps,
    }
    path = tmp_path / "plan.yaml"
    path.write_text(yaml.safe_dump(payload))
    return path


def _single_run_directory(run_root: Path) -> Path:
    children = [p for p in run_root.iterdir() if p.is_dir()]
    assert len(children) == 1
    return children[0]


def test_plan_dry_run_prints_tree_and_mermaid_without_creating_run_dir(tmp_path: Path) -> None:
    plan_path = _write_plan_file(
        tmp_path,
        thought="Demo RMSD analysis",
        steps=[
            {
                "skill": "rmsd",
                "params": {"demo": True},
                "rationale": "Measure backbone deviation.",
            }
        ],
    )

    result = runner.invoke(app, ["plan", "--from-file", str(plan_path), "--dry-run"])

    assert result.exit_code == 0, result.output
    assert "rmsd" in result.stdout
    assert "mdanalysis" in result.stdout.lower()
    assert "fingerprint" in result.stdout.lower()
    assert "```mermaid" in result.stdout
    assert "graph TD" in result.stdout
    assert not list((tmp_path / "runs").glob("*"))


def test_plan_dry_run_marks_auto_added_dependencies(tmp_path: Path) -> None:
    plan_path = _write_plan_file(
        tmp_path,
        steps=[
            {
                "skill": "fel",
                "params": {"demo": True},
                "rationale": "Free energy landscape.",
            }
        ],
    )

    result = runner.invoke(app, ["plan", "--from-file", str(plan_path), "--dry-run"])

    assert result.exit_code == 0, result.output
    assert "pca" in result.stdout
    assert "auto" in result.stdout.lower()
    assert "pca" in result.stdout and "fel" in result.stdout


def test_plan_unknown_skill_exits_nonzero_and_lists_known_skills(tmp_path: Path) -> None:
    plan_path = _write_plan_file(
        tmp_path,
        steps=[
            {
                "skill": "nonexistent-skill",
                "params": {},
                "rationale": "nope",
            }
        ],
    )

    result = runner.invoke(app, ["plan", "--from-file", str(plan_path), "--dry-run"])

    assert result.exit_code != 0
    assert "unknown skill" in result.output
    assert "rmsd" in result.output


def test_plan_invalid_params_exits_nonzero_with_field_hint(tmp_path: Path) -> None:
    plan_path = _write_plan_file(
        tmp_path,
        steps=[
            {
                "skill": "rmsd",
                "params": {"selection": 999},
                "rationale": "bad",
            }
        ],
    )

    result = runner.invoke(app, ["plan", "--from-file", str(plan_path), "--dry-run"])

    assert result.exit_code != 0
    assert "rmsd" in result.output
    assert "selection" in result.output


def test_plan_without_dry_run_executes_and_writes_run_directory(tmp_path: Path) -> None:
    plan_path = _write_plan_file(
        tmp_path,
        thought="Execute RMSD from plan file",
        steps=[
            {
                "skill": "rmsd",
                "params": {"demo": True},
                "rationale": "Run backbone RMSD.",
            }
        ],
    )

    result = runner.invoke(app, ["plan", "--from-file", str(plan_path)])

    assert result.exit_code == 0, result.output
    assert "rmsd_mean" in result.stdout

    run_dir = _single_run_directory(tmp_path / "runs")
    plan_json = json.loads((run_dir / "plan.json").read_text())
    assert plan_json["thought"] == "Execute RMSD from plan file"
    rmsd_step = next(s for s in plan_json["steps"] if s["skill"] == "rmsd")
    assert rmsd_step["rationale"] == "Run backbone RMSD."
    assert (run_dir / "trace.json").exists()


def test_plan_fel_expands_pca_and_executes(tmp_path: Path) -> None:
    plan_path = _write_plan_file(
        tmp_path,
        steps=[
            {
                "skill": "fel",
                "params": {"demo": True},
                "rationale": "Landscape from PC projection.",
            }
        ],
    )

    result = runner.invoke(app, ["plan", "--from-file", str(plan_path)])

    assert result.exit_code == 0, result.output
    run_dir = _single_run_directory(tmp_path / "runs")
    plan_json = json.loads((run_dir / "plan.json").read_text())
    assert plan_json["layers"] == [["pca"], ["fel"]]
    assert plan_json["steps"][0]["auto_added"] is True
    fel_step = next(s for s in plan_json["steps"] if s["skill"] == "fel")
    assert fel_step["rationale"] == "Landscape from PC projection."
