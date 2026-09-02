"""CLI process-boundary seam for `gmxa run rmsf`, via Typer's CliRunner.
Mirrors tests/unit/test_cli_run_rmsd.py's structure/coverage.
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


def test_run_rmsf_demo_exits_zero_and_prints_summary_statistics() -> None:
    result = runner.invoke(app, ["run", "rmsf", "--demo"])

    assert result.exit_code == 0
    assert "rmsf_mean" in result.stdout
    assert "rmsf_max" in result.stdout
    assert "rmsf_min" in result.stdout
    assert "rmsf_std" in result.stdout
    assert "n_residues" in result.stdout
    assert "flexible_regions" in result.stdout
    assert "Traceback" not in result.output


def test_run_help_lists_the_rmsf_subcommand() -> None:
    result = runner.invoke(app, ["run", "--help"])

    assert result.exit_code == 0
    assert "rmsf" in result.stdout


def test_run_rmsf_nonexistent_trajectory_path_gives_actionable_message_no_traceback(
    tmp_path: Path,
) -> None:
    result = runner.invoke(
        app,
        [
            "run",
            "rmsf",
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


def test_run_rmsf_bad_selection_syntax_is_actionable_user_error_with_trace_id() -> None:
    bad_selection = "totally not valid @@@ syntax((("

    result = runner.invoke(app, ["run", "rmsf", "--demo", "--selection", bad_selection])

    assert result.exit_code != 0
    assert "trace_id" in result.output
    assert "--selection" in result.output
    assert "Traceback" not in result.output
