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
    for subcommand in ("run", "plan", "chat", "skills", "benchmark", "config"):
        assert subcommand in result.stdout


@pytest.mark.parametrize("subcommand", ["plan", "skills", "benchmark"])
def test_placeholder_subcommand_exits_nonzero_with_human_readable_message(
    subcommand: str,
) -> None:
    result = runner.invoke(app, [subcommand])

    assert result.exit_code != 0
    assert "not implemented yet" in result.output


def test_chat_without_llm_service_exits_zero_with_install_hint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "gmx_agent.llm.availability.probe_ollama_available",
        lambda _settings: False,
    )

    result = runner.invoke(app, ["chat"])

    assert result.exit_code == 0
    assert "setup_ollama.sh" in result.stdout
    assert "not implemented yet" not in result.output
