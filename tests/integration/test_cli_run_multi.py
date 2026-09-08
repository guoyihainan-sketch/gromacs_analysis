"""Multi-skill CLI integration: ``gmxa run rmsd rmsf``."""

from __future__ import annotations

import json
import time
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
    children = [p for p in run_root.iterdir() if p.is_dir()]
    assert len(children) == 1
    return children[0]


def test_run_rmsd_rmsf_demo_parallel_faster_than_serial() -> None:
    """Regression test for ticket 32 item 3: this must compare two *real*
    measurements, not a real measurement against a hardcoded constant.
    The pre-fix version of this test only timed the combined run and
    compared it to a literal `3.0`, without ever measuring how long the two
    skills take run one after another -- so it could not actually tell
    "ran in parallel" apart from "ran serially but happened to finish under
    3 seconds".

    Ticket 02: the process pool now uses an explicit `forkserver` context
    (see `core/orchestrator.py`) instead of the platform-default `fork`.
    `forkserver`'s one-time cost of spawning its persistent template
    process (a fresh interpreter, not a copy-on-write fork of an
    already-warm parent) is much higher than `fork`'s -- and single-skill
    layers never go through the process pool at all (`cli/run.py`'s
    `run_skill_in_process` in-process path), so that one-time cost would
    otherwise land entirely on this test's first pool-using call. A
    real long-lived process pays it once and amortizes it forever; an
    untimed warm-up run reproduces that steady state instead of measuring
    process-bootstrap noise.
    """
    warmup = runner.invoke(app, ["run", "rmsd", "rmsf", "--demo"])
    assert warmup.exit_code == 0

    serial_start = time.monotonic()
    serial_rmsd = runner.invoke(app, ["run", "rmsd", "--demo"])
    serial_rmsf = runner.invoke(app, ["run", "rmsf", "--demo"])
    serial_elapsed = time.monotonic() - serial_start
    assert serial_rmsd.exit_code == 0
    assert serial_rmsf.exit_code == 0

    parallel_start = time.monotonic()
    result = runner.invoke(app, ["run", "rmsd", "rmsf", "--demo"])
    parallel_elapsed = time.monotonic() - parallel_start

    assert result.exit_code == 0
    assert "rmsd_mean" in result.stdout
    assert "rmsf_mean" in result.stdout
    # A generous margin (not e.g. "< serial_elapsed / 2"): the two skills'
    # own compute time is small relative to fixed process-pool startup cost,
    # so the *ratio* of parallel to serial time is not itself stable across
    # CI hardware -- but running two independent skills in parallel must
    # still not take longer than running them one after another.
    assert parallel_elapsed < serial_elapsed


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
    assert "rmsf_mean: 0.198534 nm" in result.stdout
    assert "rmsf_max: 0.555320 nm" in result.stdout
    assert "rmsf_min: 0.048781 nm" in result.stdout
    assert "rmsf_std: 0.125598 nm" in result.stdout
    assert "flexible_regions: 33-59, 124-133, 140-157" in result.stdout
