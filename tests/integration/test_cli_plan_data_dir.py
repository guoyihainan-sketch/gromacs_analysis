"""Integration: ``gmxa plan "<goal>" --data-dir`` discovers inputs before LLM spend."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from gmx_agent.cli.main import app

runner = CliRunner()


@pytest.fixture(autouse=True)
def _run_root_under_tmp_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GMXA_RUN_ROOT", str(tmp_path / "runs"))


def _valid_plan_response(*, skill: str = "rmsd") -> str:
    import json as json_mod

    return json_mod.dumps(
        {
            "thought": "Stability check.",
            "trajectory": "traj.dcd",
            "topology": "topo.psf",
            "steps": [
                {
                    "skill": skill,
                    "params": {"demo": True},
                    "rationale": "Backbone RMSD.",
                }
            ],
        }
    )


def test_plan_data_dir_unique_pair_injects_resolved_paths_before_generate(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    data_dir = tmp_path / "md"
    data_dir.mkdir()
    topology = data_dir / "prot.gro"
    trajectory = data_dir / "prot.xtc"
    topology.write_bytes(b"topology")
    trajectory.write_bytes(b"trajectory")

    monkeypatch.setattr("gmx_agent.cli.plan.is_llm_available", lambda _settings: True)
    calls: list[str] = []

    def fake_generate(_prompt: str, **_kwargs: object) -> str:
        calls.append(_prompt)
        return _valid_plan_response()

    monkeypatch.setattr("gmx_agent.cli.plan.generate", fake_generate)

    result = runner.invoke(
        app,
        ["plan", "check protein stability", "--data-dir", str(data_dir), "--dry-run"],
    )

    assert result.exit_code == 0, result.output
    assert len(calls) == 1
    assert str(topology.resolve()) in calls[0]
    assert str(trajectory.resolve()) in calls[0]


def test_plan_data_dir_two_stem_matched_pairs_does_not_call_generate(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    data_dir = tmp_path / "md"
    data_dir.mkdir()
    (data_dir / "run1.gro").write_bytes(b"t1")
    (data_dir / "run1.xtc").write_bytes(b"f1")
    (data_dir / "run2.gro").write_bytes(b"t2")
    (data_dir / "run2.xtc").write_bytes(b"f2")

    monkeypatch.setattr("gmx_agent.cli.plan.is_llm_available", lambda _settings: True)
    calls: list[str] = []

    def fake_generate(_prompt: str, **_kwargs: object) -> str:
        calls.append(_prompt)
        return _valid_plan_response()

    monkeypatch.setattr("gmx_agent.cli.plan.generate", fake_generate)

    result = runner.invoke(
        app,
        ["plan", "check protein stability", "--data-dir", str(data_dir), "--dry-run"],
    )

    assert result.exit_code != 0
    assert len(calls) == 0
    assert "--topology" in result.output


def test_plan_missing_data_dir_path_does_not_call_generate(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    missing = tmp_path / "does-not-exist"

    monkeypatch.setattr("gmx_agent.cli.plan.is_llm_available", lambda _settings: True)
    calls: list[str] = []

    def fake_generate(_prompt: str, **_kwargs: object) -> str:
        calls.append(_prompt)
        return _valid_plan_response()

    monkeypatch.setattr("gmx_agent.cli.plan.generate", fake_generate)

    result = runner.invoke(
        app,
        ["plan", "check protein stability", "--data-dir", str(missing), "--dry-run"],
    )

    assert result.exit_code != 0
    assert len(calls) == 0
    assert "--data-dir" in result.output


def test_plan_from_file_with_data_dir_is_error_and_skips_generate(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    data_dir = tmp_path / "md"
    data_dir.mkdir()
    (data_dir / "prot.gro").write_bytes(b"topology")
    (data_dir / "prot.xtc").write_bytes(b"trajectory")
    plan_path = tmp_path / "plan.yaml"
    plan_path.write_text(
        yaml.safe_dump(
            {
                "trajectory": "traj.dcd",
                "topology": "topo.psf",
                "thought": "demo",
                "steps": [
                    {
                        "skill": "rmsd",
                        "params": {"demo": True},
                        "rationale": "smoke",
                    }
                ],
            }
        )
    )

    monkeypatch.setattr("gmx_agent.cli.plan.is_llm_available", lambda _settings: True)
    calls: list[str] = []

    def fake_generate(_prompt: str, **_kwargs: object) -> str:
        calls.append(_prompt)
        return _valid_plan_response()

    monkeypatch.setattr("gmx_agent.cli.plan.generate", fake_generate)

    result = runner.invoke(
        app,
        ["plan", "--from-file", str(plan_path), "--data-dir", str(data_dir), "--dry-run"],
    )

    assert result.exit_code != 0
    assert len(calls) == 0
    assert "--data-dir" in result.output or "--from-file" in result.output.lower()


def test_plan_topology_without_trajectory_errors_before_generate(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    topology = tmp_path / "prot.gro"
    topology.write_bytes(b"topology")

    monkeypatch.setattr("gmx_agent.cli.plan.is_llm_available", lambda _settings: True)
    calls: list[str] = []

    def fake_generate(_prompt: str, **_kwargs: object) -> str:
        calls.append(_prompt)
        return _valid_plan_response()

    monkeypatch.setattr("gmx_agent.cli.plan.generate", fake_generate)

    result = runner.invoke(
        app,
        ["plan", "check protein stability", "--topology", str(topology), "--dry-run"],
    )

    assert result.exit_code != 0
    assert len(calls) == 0
    assert "both" in result.output.lower()
    assert "--data-dir" in result.output or "--trajectory" in result.output
