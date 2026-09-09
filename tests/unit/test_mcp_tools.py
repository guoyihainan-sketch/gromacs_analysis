"""MCP skill tools must run through the shared execute_plan kernel."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from gmx_agent.config.settings import Settings
from gmx_agent.core.logging_setup import set_trace_id


def test_mcp_tools_source_calls_execute_plan() -> None:
    source_path = Path(__file__).resolve().parents[2] / "src" / "gmx_agent" / "mcp" / "tools.py"
    tree = ast.parse(source_path.read_text(encoding="utf-8"), filename=str(source_path))
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "gmx_agent.core.run_lifecycle":
            imported.extend(alias.name for alias in node.names)
    assert "execute_plan" in imported
    assert "prepare_started_run" in imported


def test_mcp_rmsd_demo_returns_envelope_via_execute_plan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    set_trace_id("mcp-rmsd")
    settings = Settings(run_root=tmp_path / "runs")
    from gmx_agent.mcp.tools import execute_skill_tool

    envelope = execute_skill_tool("rmsd", {"demo": True}, settings=settings, trace_id="mcp-rmsd")

    assert envelope["status"] == "ok"
    assert "rmsd_mean" in envelope["metrics"]
    assert envelope["backend"] == "mdanalysis"
    assert envelope["run_dir"]
    assert envelope["artifacts"]
    assert all("path" in artifact and "kind" in artifact for artifact in envelope["artifacts"])
