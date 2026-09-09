"""MCP SDK wrapper tests. Skipped when the optional extra is not installed."""

from __future__ import annotations

import pytest


def test_mcp_tools_advertise_params_json_schema() -> None:
    pytest.importorskip("mcp")
    from gmx_agent.core.tool_schema import tool_schema_for_skill
    from gmx_agent.mcp.server import mcp_tools
    from gmx_agent.skills.registry import all_skills

    advertised = {tool.name: tool for tool in mcp_tools()}
    assert set(advertised) == set(all_skills())
    for name, skill_cls in all_skills().items():
        schema = tool_schema_for_skill(skill_cls)
        assert advertised[name].input_schema == schema["parameters"]
        assert advertised[name].description == skill_cls.description


def test_build_server_registers_list_and_call_handlers() -> None:
    pytest.importorskip("mcp")
    from gmx_agent.mcp.server import build_server

    assert build_server() is not None


def test_list_tools_handler_returns_every_registered_skill() -> None:
    pytest.importorskip("mcp")
    import anyio

    from gmx_agent.mcp.server import _list_tools
    from gmx_agent.skills.registry import all_skills

    async def _run() -> object:
        return await _list_tools(None, None)  # type: ignore[arg-type]

    result = anyio.run(_run)
    assert {tool.name for tool in result.tools} == set(all_skills())
