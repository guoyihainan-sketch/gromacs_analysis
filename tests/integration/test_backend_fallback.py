"""CLI graceful backend fallback without GROMACS installed (ticket 11)."""

import pytest
from typer.testing import CliRunner

from gmx_agent.cli.main import app


def test_run_rmsd_with_backend_gmx_falls_back_on_machine_without_gromacs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("gmx_agent.backends.resolution.probe_gmx_available", lambda: False)
    runner = CliRunner()
    result = runner.invoke(
        app, ["run", "rmsd", "--demo", "--backend", "gmx"], catch_exceptions=False
    )
    combined = f"{result.stdout}\n{result.stderr}"
    assert result.exit_code == 0, combined
    assert "fell back" in combined.lower()
