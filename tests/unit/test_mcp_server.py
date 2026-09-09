"""MCP SDK wrapper tests. Skipped when the optional extra is not installed."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from gmx_agent.config.settings import Settings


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


def test_call_tool_sets_is_error_for_blocked_and_interrupted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pytest.importorskip("mcp")
    import anyio

    from gmx_agent.mcp import server

    envelopes = {
        "ok": {"status": "ok"},
        "skipped": {"status": "skipped"},
        "failed": {"status": "failed"},
        "blocked": {"status": "blocked", "user_actionable_message": "upstream failed"},
        "interrupted": {"status": "interrupted", "user_actionable_message": "interrupted"},
    }

    monkeypatch.setattr(
        server,
        "execute_skill_tool",
        lambda name, arguments: envelopes[name],
    )

    async def _call(name: str) -> object:
        return await server._call_tool(
            None,  # type: ignore[arg-type]
            SimpleNamespace(name=name, arguments={}),  # type: ignore[arg-type]
        )

    ok = anyio.run(_call, "ok")
    skipped = anyio.run(_call, "skipped")
    failed = anyio.run(_call, "failed")
    blocked = anyio.run(_call, "blocked")
    interrupted = anyio.run(_call, "interrupted")

    assert ok.is_error is False
    assert skipped.is_error is False
    assert failed.is_error is True
    assert blocked.is_error is True
    assert interrupted.is_error is True


def test_call_tool_awaits_execute_skill_tool_in_a_worker_thread(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pytest.importorskip("mcp")
    import anyio

    from gmx_agent.mcp import server
    from gmx_agent.mcp.tools import execute_skill_tool

    seen: list[tuple[object, ...]] = []

    async def fake_run_sync(func: object, *args: object) -> dict[str, object]:
        seen.append((func, *args))
        return {"status": "blocked", "user_actionable_message": "upstream failed"}

    monkeypatch.setattr(anyio.to_thread, "run_sync", fake_run_sync)

    async def _run() -> object:
        return await server._call_tool(
            None,  # type: ignore[arg-type]
            SimpleNamespace(name="fel", arguments={"demo": True}),  # type: ignore[arg-type]
        )

    result = anyio.run(_run)
    assert seen == [(execute_skill_tool, "fel", {"demo": True})]
    assert result.is_error is True


def test_mcp_main_configures_logging_before_stdio(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("mcp")
    order: list[str] = []
    settings = Settings(log_file=tmp_path / "mcp.log")

    monkeypatch.setattr(
        "gmx_agent.config.settings.load_settings",
        lambda: order.append("settings") or settings,
    )
    monkeypatch.setattr(
        "gmx_agent.core.logging_setup.configure_logging",
        lambda _settings: order.append("logging"),
    )
    monkeypatch.setattr(
        "gmx_agent.mcp.server.run_stdio",
        lambda: order.append("stdio"),
    )

    from gmx_agent.mcp import main

    main()
    assert order == ["settings", "logging", "stdio"]
