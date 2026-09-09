"""CLI and MCP must project the same tool-result envelope for the same params."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from gmx_agent.cli.main import app
from gmx_agent.config.settings import Settings
from gmx_agent.core.logging_setup import set_trace_id

pytest.importorskip("mcp")

from gmx_agent.core.tool_result import project_tool_result_from_run_dir  # noqa: E402
from gmx_agent.mcp.tools import execute_skill_tool  # noqa: E402

runner = CliRunner()

_EXCLUDED = frozenset({"trace_id", "duration_s", "run_dir"})


@pytest.fixture(autouse=True)
def _isolate_config_layers(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(Path, "home", lambda: home)
    for key in (
        "GMXA_LOG_LEVEL",
        "GMXA_LOG_FILE",
        "GMXA_DEFAULT_BACKEND",
        "GMXA_RUN_ROOT",
        "GMXA_LLM_BASE_URL",
        "GMXA_LLM_MODEL",
        "GMXA_LLM_PROBE_TIMEOUT_S",
        "GMXA_TOOL_RESULT_MAX_BYTES",
    ):
        monkeypatch.delenv(key, raising=False)


def _single_run_directory(run_root: Path) -> Path:
    children = [path for path in run_root.iterdir() if path.is_dir()]
    assert len(children) == 1, f"expected one run dir under {run_root}, got {children}"
    return children[0]


def _comparable(envelope: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in envelope.items() if key not in _EXCLUDED}


def test_cli_and_mcp_demo_rmsd_envelopes_match(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli_root = tmp_path / "via_cli"
    monkeypatch.setenv("GMXA_RUN_ROOT", str(cli_root))
    cli_result = runner.invoke(app, ["run", "rmsd", "--demo", "--backend", "mdanalysis"])
    assert cli_result.exit_code == 0, cli_result.output
    cli_envelope = project_tool_result_from_run_dir(_single_run_directory(cli_root), target="rmsd")

    mcp_root = tmp_path / "via_mcp"
    set_trace_id("mcp-contract")
    mcp_envelope = execute_skill_tool(
        "rmsd",
        {"demo": True},
        settings=Settings(run_root=mcp_root),
        trace_id="mcp-contract",
        backend_choice="mdanalysis",
    )

    assert _comparable(cli_envelope) == _comparable(mcp_envelope)
    assert cli_envelope["status"] == "ok"
    assert "rmsd_mean" in cli_envelope["metrics"]
    assert cli_envelope["backend"] == "mdanalysis"
