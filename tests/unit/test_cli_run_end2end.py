"""CLI process-boundary seam for `gmxa run end2end`, via Typer's CliRunner."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from gmx_agent.cli.main import app

pytest.importorskip("MDAnalysisTests")

runner = CliRunner()


@pytest.fixture(autouse=True)
def _run_root_under_tmp_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GMXA_RUN_ROOT", str(tmp_path / "runs"))


def test_run_end2end_demo_exits_zero_and_prints_summary_statistics() -> None:
    result = runner.invoke(app, ["run", "end2end", "--demo"])

    assert result.exit_code == 0
    assert "distance_mean" in result.stdout
    assert "distance_max" in result.stdout
    assert "distance_min" in result.stdout
    assert "n_frames" in result.stdout
    assert "Traceback" not in result.output


def test_run_help_lists_the_end2end_subcommand() -> None:
    result = runner.invoke(app, ["run", "--help"])

    assert result.exit_code == 0
    assert "end2end" in result.stdout


def test_run_rmsd_and_end2end_together_demo_exits_zero() -> None:
    result = runner.invoke(app, ["run", "rmsd", "end2end", "--demo"])

    assert result.exit_code == 0
    assert "rmsd_mean" in result.stdout
    assert "distance_mean" in result.stdout
    assert "Traceback" not in result.output
