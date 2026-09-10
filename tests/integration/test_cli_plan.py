"""Integration: ``gmxa plan --from-file`` dry-run and execution."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import typer
import yaml
from typer.testing import CliRunner

from gmx_agent.cli.main import app
from gmx_agent.core.errors import UserInputError
from gmx_agent.core.fingerprint import fingerprint_for_skill_step
from gmx_agent.skills.pca.skill import PcaSkill
from gmx_agent.skills.rmsd.skill import RmsdSkill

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


def test_plan_dry_run_accepts_auto_backend(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GMXA_DEFAULT_BACKEND", "auto")
    plan_path = _write_plan_file(
        tmp_path,
        steps=[
            {
                "skill": "rmsd",
                "params": {"demo": True},
                "rationale": "Measure deviation.",
            }
        ],
    )

    result = runner.invoke(app, ["plan", "--from-file", str(plan_path), "--dry-run"])

    assert result.exit_code == 0, result.output
    assert "unknown compute backend" not in result.output.lower()
    assert "InternalError" not in result.output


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


def test_plan_from_file_honors_backend_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from gmx_agent.backends.resolution import resolve_run_backend as real_resolve

    seen: list[str] = []

    def spy(requested: str, **kwargs: object) -> object:
        seen.append(requested)
        return real_resolve(requested, **kwargs)

    monkeypatch.setattr("gmx_agent.backends.resolution.resolve_run_backend", spy)

    plan_path = _write_plan_file(
        tmp_path,
        steps=[
            {
                "skill": "rmsd",
                "params": {"demo": True},
                "rationale": "Measure backbone deviation.",
            }
        ],
    )
    result = runner.invoke(app, ["plan", "--from-file", str(plan_path), "--backend", "gmx"])

    assert result.exit_code == 0, result.output
    assert "gmx" in seen


def test_plan_dry_run_honors_backend_flag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from gmx_agent.backends.resolution import resolve_run_backend as real_resolve

    seen: list[str] = []

    def spy(requested: str, **kwargs: object) -> object:
        seen.append(requested)
        return real_resolve(requested, **kwargs)

    monkeypatch.setattr("gmx_agent.backends.resolution.resolve_run_backend", spy)
    plan_path = _write_plan_file(
        tmp_path,
        steps=[
            {
                "skill": "rmsd",
                "params": {"demo": True},
                "rationale": "Measure backbone deviation.",
            }
        ],
    )
    result = runner.invoke(
        app, ["plan", "--from-file", str(plan_path), "--dry-run", "--backend", "gmx"]
    )

    assert result.exit_code == 0, result.output
    assert "gmx" in seen


def test_plan_keeps_per_skill_selection_params(tmp_path: Path) -> None:
    plan_path = _write_plan_file(
        tmp_path,
        thought="Different selections must not clobber each other.",
        steps=[
            {
                "skill": "rmsd",
                "params": {"demo": True, "selection": "backbone"},
                "rationale": "Backbone RMSD.",
            },
            {
                "skill": "rmsf",
                "params": {"demo": True, "selection": "protein"},
                "rationale": "Protein RMSF.",
            },
        ],
    )
    result = runner.invoke(app, ["plan", "--from-file", str(plan_path)])
    assert result.exit_code == 0, result.output

    run_dir = _single_run_directory(tmp_path / "runs")
    trace = json.loads((run_dir / "trace.json").read_text())
    # Plan YAML supplies trajectory/topology on every Params even with --demo.
    backbone_params = RmsdSkill.Params(
        demo=True,
        selection="backbone",
        trajectory=Path("traj.dcd"),
        topology=Path("topo.psf"),
    )
    protein_params = RmsdSkill.Params(
        demo=True,
        selection="protein",
        trajectory=Path("traj.dcd"),
        topology=Path("topo.psf"),
    )
    backbone_fp, _ = fingerprint_for_skill_step(
        RmsdSkill, backbone_params, backend_name="mdanalysis"
    )
    protein_fp, _ = fingerprint_for_skill_step(RmsdSkill, protein_params, backend_name="mdanalysis")
    assert backbone_fp != protein_fp
    rmsd_step = next(step for step in trace["steps"] if step["skill"] == "rmsd")
    assert rmsd_step["fingerprint"] == backbone_fp


def test_plan_rejects_duplicate_skill_steps(tmp_path: Path) -> None:
    plan_path = _write_plan_file(
        tmp_path,
        steps=[
            {
                "skill": "rmsd",
                "params": {"demo": True, "selection": "backbone"},
                "rationale": "first",
            },
            {
                "skill": "rmsd",
                "params": {"demo": True, "selection": "protein"},
                "rationale": "second",
            },
        ],
    )

    result = runner.invoke(app, ["plan", "--from-file", str(plan_path), "--dry-run"])

    assert result.exit_code == 2
    assert "duplicate" in result.output.lower()
    assert "rmsd" in result.output


def test_plan_skill_failure_exits_one_with_real_error_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan_path = _write_plan_file(
        tmp_path,
        steps=[
            {
                "skill": "rmsd",
                "params": {"demo": True},
                "rationale": "Will fail at Skill.run.",
            }
        ],
    )

    def _failing_run(self, ctx, params):  # type: ignore[no-untyped-def]
        raise UserInputError("synthetic rmsd failure")

    monkeypatch.setattr("gmx_agent.skills.rmsd.skill.RmsdSkill.run", _failing_run)
    result = runner.invoke(app, ["plan", "--from-file", str(plan_path)])

    assert result.exit_code == 1
    assert "synthetic rmsd failure" in result.output
    # classify(typer.Exit) yields InternalError('') and a second
    # " (trace_id: …)" line with no message — that must not appear.
    blank_reclassified = [
        line for line in result.output.splitlines() if line.startswith(" (trace_id:")
    ]
    assert blank_reclassified == [], result.output


def test_plan_interrupt_exits_130(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plan_path = _write_plan_file(
        tmp_path,
        steps=[
            {
                "skill": "rmsd",
                "params": {"demo": True},
                "rationale": "Interrupted before compute.",
            }
        ],
    )

    def _interrupt(*_args: object, **_kwargs: object) -> None:
        raise typer.Exit(code=130)

    monkeypatch.setattr("gmx_agent.cli.plan.run_from_targets", _interrupt)
    result = runner.invoke(app, ["plan", "--from-file", str(plan_path)])

    assert result.exit_code == 130


def test_auto_pca_follows_fel_demo_not_sibling_rmsd_demo(tmp_path: Path) -> None:
    from MDAnalysis.tests.datafiles import DCD, PSF

    topology = Path(PSF)
    trajectory = Path(DCD)
    plan_path = tmp_path / "mixed.yaml"
    plan_path.write_text(
        yaml.safe_dump(
            {
                "trajectory": "traj.dcd",
                "topology": "topo.psf",
                "thought": "rmsd on AdK demo; fel on an explicit trajectory.",
                "steps": [
                    {
                        "skill": "rmsd",
                        "params": {"demo": True},
                        "rationale": "Demo RMSD must not leak demo=True to pca.",
                    },
                    {
                        "skill": "fel",
                        "params": {
                            "trajectory": str(trajectory),
                            "topology": str(topology),
                        },
                        "rationale": "Real-input FEL; auto-pca must follow this step.",
                    },
                ],
            }
        )
    )

    result = runner.invoke(app, ["plan", "--from-file", str(plan_path)])
    assert result.exit_code == 0, result.output

    run_dir = _single_run_directory(tmp_path / "runs")
    plan_json = json.loads((run_dir / "plan.json").read_text())
    pca_plan = next(step for step in plan_json["steps"] if step["skill"] == "pca")
    assert pca_plan["auto_added"] is True

    trace = json.loads((run_dir / "trace.json").read_text())
    pca_step = next(step for step in trace["steps"] if step["skill"] == "pca")
    real_params = PcaSkill.Params(demo=False, trajectory=trajectory, topology=topology)
    leaked_demo_params = PcaSkill.Params(
        demo=True, trajectory=Path("traj.dcd"), topology=Path("topo.psf")
    )
    real_fp, _ = fingerprint_for_skill_step(PcaSkill, real_params, backend_name="mdanalysis")
    leaked_fp, _ = fingerprint_for_skill_step(
        PcaSkill, leaked_demo_params, backend_name="mdanalysis"
    )
    assert real_fp != leaked_fp
    assert pca_step["fingerprint"] == real_fp
    assert pca_step["fingerprint"] != leaked_fp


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


def test_plan_max_steps_without_react_is_rejected() -> None:
    result = runner.invoke(app, ["plan", "analyze rmsd", "--max-steps", "3"])

    assert result.exit_code != 0, result.output
    assert "--max-steps" in result.output
    assert "--react" in result.output


def test_plan_from_file_workers_reaches_run_from_targets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, object] = {}

    def spy(*_args: object, **kwargs: object) -> None:
        seen.update(kwargs)

    monkeypatch.setattr("gmx_agent.cli.plan.run_from_targets", spy)
    plan_path = _write_plan_file(
        tmp_path,
        steps=[
            {
                "skill": "rmsd",
                "params": {"demo": True},
                "rationale": "RMSD",
            },
            {
                "skill": "rmsf",
                "params": {"demo": True},
                "rationale": "RMSF",
            },
        ],
    )

    result = runner.invoke(app, ["plan", "--from-file", str(plan_path), "--workers", "4"])

    assert result.exit_code == 0, result.output
    assert seen["workers"] == 4


def test_root_verbose_plan_from_file_is_accepted(tmp_path: Path) -> None:
    plan_path = _write_plan_file(
        tmp_path,
        steps=[
            {
                "skill": "rmsd",
                "params": {"demo": True},
                "rationale": "dry-run under root verbose",
            }
        ],
    )

    result = runner.invoke(app, ["--verbose", "plan", "--from-file", str(plan_path), "--dry-run"])

    assert result.exit_code == 0, result.output
    assert "No such option" not in result.output
