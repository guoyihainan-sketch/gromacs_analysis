"""Integration: core CLI paths work with no inference service and probe mocked unavailable."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from gmx_agent.cli.main import app
from gmx_agent.llm.availability import LLM_UNAVAILABLE_HINT

runner = CliRunner()
pytestmark = pytest.mark.usefixtures("isolate_config_file_layers")


@pytest.fixture(autouse=True)
def _llm_probe_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "gmx_agent.llm.availability.probe_ollama_available",
        lambda _settings: False,
    )


def test_run_rmsd_demo_exits_zero_without_llm_service(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("GMXA_RUN_ROOT", str(tmp_path / "runs"))

    result = runner.invoke(app, ["run", "rmsd", "--demo"])

    assert result.exit_code == 0, result.output
    assert "rmsd_mean" in result.stdout


def test_config_show_exits_zero_without_llm_service() -> None:
    result = runner.invoke(app, ["config", "show"])

    assert result.exit_code == 0, result.output
    assert "llm_base_url=" in result.stdout
    assert "llm_model=" in result.stdout
    assert "llm_probe_timeout_s=" in result.stdout
    assert "llm_tags_path=" in result.stdout


def test_chat_exits_one_with_install_hint_when_llm_unavailable() -> None:
    result = runner.invoke(app, ["chat"])

    assert result.exit_code == 1, result.output
    assert LLM_UNAVAILABLE_HINT.strip() in result.stdout.strip()
    assert "Traceback" not in result.output
