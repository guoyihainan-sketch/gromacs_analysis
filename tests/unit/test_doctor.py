"""Preflight doctor report: injected Ollama check, GROMACS probe, strict mode."""

from pathlib import Path

import pytest

from gmx_agent.backends.gmx_subprocess import gmx_version, probe_gmx_available
from gmx_agent.config.settings import Settings
from gmx_agent.core.doctor import CheckStatus, DoctorCheck, run_doctor


@pytest.fixture(autouse=True)
def _clear_gmx_probe_caches() -> None:
    probe_gmx_available.cache_clear()
    gmx_version.cache_clear()


def _ollama_warn(_settings: Settings) -> DoctorCheck:
    return DoctorCheck(name="ollama", status=CheckStatus.WARN, detail="cannot reach Ollama")


def test_run_doctor_warns_on_missing_gmx_and_injected_ollama_without_failing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("gmx_agent.core.doctor.gmx_executable", lambda: None)
    monkeypatch.setattr("gmx_agent.core.doctor.probe_gmx_available", lambda: False)

    report = run_doctor(Settings(run_root=tmp_path / "runs"), ollama_check=_ollama_warn)

    assert report.failed is False
    text = report.format_text()
    assert text.startswith("gmx-agent doctor")
    assert "[warn] gromacs" in text
    assert "[warn] ollama" in text


def test_strict_rewrites_gromacs_and_ollama_warns_to_fail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("gmx_agent.core.doctor.gmx_executable", lambda: None)
    monkeypatch.setattr("gmx_agent.core.doctor.probe_gmx_available", lambda: False)

    report = run_doctor(
        Settings(run_root=tmp_path / "runs"),
        strict=True,
        ollama_check=_ollama_warn,
    )

    assert report.failed is True
    text = report.format_text()
    assert "[fail] gromacs" in text
    assert "[fail] ollama" in text


def test_data_dir_with_only_topology_warns_and_lists_inventory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("gmx_agent.core.doctor.gmx_executable", lambda: None)
    monkeypatch.setattr("gmx_agent.core.doctor.probe_gmx_available", lambda: False)
    data_dir = tmp_path / "md_outputs"
    data_dir.mkdir()
    (data_dir / "protein.gro").write_bytes(b"topology")
    settings = Settings(run_root=tmp_path / "runs")

    report = run_doctor(settings, data_dir=data_dir, ollama_check=_ollama_warn)

    assert report.failed is False
    text = report.format_text()
    assert "[warn] data_dir" in text
    assert "data discovery:" in text
    assert "protein.gro" in text
    assert "(none)" in text

    strict_report = run_doctor(settings, data_dir=data_dir, strict=True, ollama_check=_ollama_warn)
    assert strict_report.failed is True
    assert "[fail] data_dir" in strict_report.format_text()
