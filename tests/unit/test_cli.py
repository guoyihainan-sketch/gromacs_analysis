"""CLI process-boundary tests: invoke the Typer app via CliRunner."""

from importlib import metadata as importlib_metadata

import pytest
from typer.testing import CliRunner

from gmx_agent.cli.main import app

runner = CliRunner()


def test_version_flag_prints_installed_version_and_exits_zero() -> None:
    result = runner.invoke(app, ["--version"])

    assert result.exit_code == 0
    assert result.stdout.strip() == importlib_metadata.version("gmx-agent")


def test_help_lists_all_placeholder_subcommands() -> None:
    result = runner.invoke(app, ["--help"])

    assert result.exit_code == 0
    for subcommand in ("run", "plan", "chat", "skills", "benchmark", "config", "doctor"):
        assert subcommand in result.stdout


def test_benchmark_help_documents_its_options() -> None:
    result = runner.invoke(app, ["benchmark", "--help"])

    assert result.exit_code == 0
    for flag in ("--skills", "--workers", "--repeats", "--output-dir"):
        assert flag in result.output
    help_text = result.output
    assert "1-worker" in help_text
    assert "first value is the serial baseline" not in help_text


def test_chat_without_llm_service_exits_one_with_install_hint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "gmx_agent.llm.availability.probe_ollama_available",
        lambda _settings: False,
    )

    result = runner.invoke(app, ["chat"])

    assert result.exit_code == 1
    assert "setup_ollama.sh" in result.stdout
    assert "not implemented yet" not in result.output
