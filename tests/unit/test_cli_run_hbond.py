"""CLI process-boundary seam for `gmxa run hbond`, via Typer's CliRunner."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from gmx_agent.cli.main import app

pytest.importorskip("MDAnalysisTests")

runner = CliRunner()


@pytest.fixture(autouse=True)
def _run_root_under_tmp_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GMXA_RUN_ROOT", str(tmp_path / "runs"))


def test_run_hbond_demo_exits_zero_and_prints_summary_statistics() -> None:
    result = runner.invoke(app, ["run", "hbond", "--demo"])

    assert result.exit_code == 0
    assert "hbond_mean" in result.stdout
    assert "hbond_max" in result.stdout
    assert "hbond_min" in result.stdout
    assert "hbond_std" in result.stdout
    assert "n_frames" in result.stdout
    assert "top_pairs" in result.stdout
    assert "Traceback" not in result.output


def test_run_help_lists_the_hbond_subcommand() -> None:
    result = runner.invoke(app, ["run", "--help"])

    assert result.exit_code == 0
    assert "hbond" in result.stdout


def test_run_hbond_nonexistent_trajectory_path_gives_actionable_message_no_traceback(
    tmp_path: Path,
) -> None:
    result = runner.invoke(
        app,
        [
            "run",
            "hbond",
            "--trajectory",
            str(tmp_path / "missing.xtc"),
            "--topology",
            str(tmp_path / "missing.psf"),
        ],
    )

    assert result.exit_code != 0
    assert "not found" in result.output
    assert "trace_id" in result.output
    assert "Traceback" not in result.output
