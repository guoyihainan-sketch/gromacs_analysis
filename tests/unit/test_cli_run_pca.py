"""CLI process-boundary seam for `gmxa run pca`, via Typer's CliRunner.
Mirrors tests/unit/test_cli_run_rmsf.py's structure/coverage.
"""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from gmx_agent.cli.main import app

pytest.importorskip("MDAnalysisTests")

runner = CliRunner()


@pytest.fixture(autouse=True)
def _run_root_under_tmp_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GMXA_RUN_ROOT", str(tmp_path / "runs"))


def test_run_pca_demo_exits_zero_and_prints_variance_metrics() -> None:
    result = runner.invoke(app, ["run", "pca", "--demo", "--n-components", "5"])

    assert result.exit_code == 0
    assert "pc1_variance_fraction" in result.stdout
    assert "pc1_cumulated_variance" in result.stdout
    assert "n_components" in result.stdout
    assert "n_frames" in result.stdout
    assert "Traceback" not in result.output


def test_run_pca_demo_accepts_the_no_align_escape_hatch() -> None:
    result = runner.invoke(app, ["run", "pca", "--demo", "--no-align"])

    assert result.exit_code == 0, result.output
    assert "Traceback" not in result.output


def test_run_help_lists_the_pca_subcommand() -> None:
    result = runner.invoke(app, ["run", "--help"])

    assert result.exit_code == 0
    assert "pca" in result.stdout


def test_run_pca_nonexistent_trajectory_path_gives_actionable_message_no_traceback(
    tmp_path: Path,
) -> None:
    result = runner.invoke(
        app,
        [
            "run",
            "pca",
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
