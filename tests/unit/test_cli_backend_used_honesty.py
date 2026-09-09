"""In-skill compute must not claim the configured backend in stdout/trace/report."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from gmx_agent.cli.main import app

runner = CliRunner()


@pytest.fixture(autouse=True)
def _run_root_under_tmp_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GMXA_RUN_ROOT", str(tmp_path / "runs"))


def test_pca_cli_stdout_does_not_claim_configured_gmx_backend() -> None:
    result = runner.invoke(app, ["--set", "lang=en", "run", "pca", "--backend", "gmx", "--demo"])

    assert result.exit_code == 0, result.output
    assert "pca (gmx backend" not in result.stdout
    assert "pca (mdanalysis backend" not in result.stdout


def test_pca_trace_and_report_do_not_claim_configured_gmx_backend(tmp_path: Path) -> None:
    result = runner.invoke(app, ["run", "pca", "--backend", "gmx", "--demo"])

    assert result.exit_code == 0, result.output
    run_dir = next((tmp_path / "runs").iterdir())
    trace = json.loads((run_dir / "trace.json").read_text(encoding="utf-8"))
    pca_step = next(step for step in trace["steps"] if step["skill"] == "pca")
    backend = pca_step.get("backend_used", pca_step.get("backend"))
    assert backend is None
    report = (run_dir / "report.md").read_text(encoding="utf-8")
    assert "n/a — computed in-skill" in report
    assert pca_step.get("backend") != "gmx"
