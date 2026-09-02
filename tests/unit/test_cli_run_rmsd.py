"""CLI process-boundary seam for `gmxa run rmsd`, via Typer's CliRunner."""

import pytest
from typer.testing import CliRunner

from gmx_agent.cli.main import app

pytest.importorskip("MDAnalysisTests")

runner = CliRunner()


def test_run_rmsd_demo_exits_zero_and_prints_summary_statistics() -> None:
    result = runner.invoke(app, ["run", "rmsd", "--demo"])

    assert result.exit_code == 0
    assert "rmsd_mean" in result.stdout
    assert "rmsd_max" in result.stdout
    assert "rmsd_min" in result.stdout
    assert "rmsd_std" in result.stdout
    assert "n_frames" in result.stdout
    assert "converged" in result.stdout
    assert "Traceback" not in result.output


def test_run_help_lists_the_rmsd_subcommand() -> None:
    result = runner.invoke(app, ["run", "--help"])

    assert result.exit_code == 0
    assert "rmsd" in result.stdout


def test_run_rmsd_nonexistent_trajectory_path_gives_actionable_message_no_traceback() -> None:
    result = runner.invoke(
        app,
        [
            "run",
            "rmsd",
            "--trajectory",
            "/no/such/trajectory.xtc",
            "--topology",
            "/no/such/topology.psf",
        ],
    )

    assert result.exit_code != 0
    assert "not found" in result.output
    assert "trace_id" in result.output
    assert "Traceback" not in result.output


def test_run_rmsd_internal_error_shows_trace_id_and_no_traceback_unless_verbose() -> None:
    # An unparsable MDAnalysis selection string surfaces as MDAnalysis.exceptions.SelectionError,
    # which classify() has no special case for -- exactly the "internal error" scenario.
    bad_selection = "totally not valid @@@ syntax((("

    result = runner.invoke(app, ["run", "rmsd", "--demo", "--selection", bad_selection])

    assert result.exit_code != 0
    assert "trace_id" in result.output
    assert "Traceback" not in result.output

    verbose_result = runner.invoke(
        app, ["--verbose", "run", "rmsd", "--demo", "--selection", bad_selection]
    )

    assert verbose_result.exit_code != 0
    assert "Traceback" in verbose_result.output
