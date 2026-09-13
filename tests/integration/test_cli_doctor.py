"""CLI preflight: ``gmxa doctor`` exit codes when probes are patched."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from gmx_agent.backends.gmx_subprocess import gmx_version, probe_gmx_available
from gmx_agent.cli.main import app

runner = CliRunner()


@pytest.fixture(autouse=True)
def _clear_gmx_probe_caches() -> None:
    probe_gmx_available.cache_clear()
    gmx_version.cache_clear()


def _patch_missing_probes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GMXA_RUN_ROOT", str(tmp_path / "runs"))
    monkeypatch.setattr("gmx_agent.cli.doctor.probe_ollama_available", lambda _settings: False)
    monkeypatch.setattr("gmx_agent.core.doctor.gmx_executable", lambda: None)
    monkeypatch.setattr("gmx_agent.core.doctor.probe_gmx_available", lambda: False)


def test_doctor_exits_zero_when_gmx_and_ollama_are_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_missing_probes(monkeypatch, tmp_path)

    result = runner.invoke(app, ["doctor"])

    assert result.exit_code == 0, result.output
    assert "gmx-agent doctor" in result.stdout
    assert "[warn] gromacs" in result.stdout
    assert "[warn] ollama" in result.stdout


def test_doctor_strict_exits_nonzero_when_ollama_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_missing_probes(monkeypatch, tmp_path)

    result = runner.invoke(app, ["doctor", "--strict"])

    assert result.exit_code == 2, result.output
    assert "[fail] ollama" in result.stdout
