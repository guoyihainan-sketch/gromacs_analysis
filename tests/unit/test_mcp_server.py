"""MCP SDK wrapper tests. Skipped when the optional extra is not installed."""

from __future__ import annotations

import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest

from gmx_agent.config.settings import Settings


def _sdk(module: str, name: str) -> Any:
    """SDK symbol loaded as a side effect of importing `gmx_agent.mcp.server`.

    Tests must not `import mcp` — `scripts/boundary_guard.py` allows that
    stack only under `gmx_agent/mcp/` and `gmx_agent/api/`.
    """
    return getattr(sys.modules[module], name)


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


def test_call_tool_awaits_execute_skill_tool_in_a_worker_thread(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pytest.importorskip("mcp")
    import anyio

    from gmx_agent.mcp import server
    from gmx_agent.mcp.tools import execute_skill_tool

    call_tool_params = _sdk("mcp.types", "CallToolRequestParams")
    seen: list[tuple[object, ...]] = []

    async def fake_run_sync(func: object, *args: object) -> dict[str, object]:
        seen.append((func, *args))
        return {"status": "blocked", "user_actionable_message": "upstream failed"}

    monkeypatch.setattr(anyio.to_thread, "run_sync", fake_run_sync)

    async def _run() -> object:
        return await server._call_tool(
            None,  # type: ignore[arg-type]
            call_tool_params(name="fel", arguments={"demo": True}),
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


def test_build_server_run_lists_and_calls_tools_through_sdk_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pytest.importorskip("mcp")
    import anyio

    from gmx_agent.mcp import server as server_mod
    from gmx_agent.skills.registry import all_skills

    client_cls = _sdk("mcp.client.client", "Client")
    envelopes = {
        "ok": {"status": "ok"},
        "skipped": {"status": "skipped"},
        "failed": {"status": "failed"},
        "blocked": {"status": "blocked", "user_actionable_message": "upstream failed"},
        "interrupted": {"status": "interrupted", "user_actionable_message": "interrupted"},
    }
    monkeypatch.setattr(
        server_mod,
        "execute_skill_tool",
        lambda name, arguments: envelopes[name],
    )

    async def _run() -> tuple[set[str], dict[str, bool]]:
        mcp_server = server_mod.build_server()
        async with client_cls(mcp_server, mode="legacy", raise_exceptions=True) as client:
            listed = await client.list_tools()
            errors = {name: (await client.call_tool(name, {})).is_error for name in envelopes}
        return {tool.name for tool in listed.tools}, errors

    names, errors = anyio.run(_run)
    assert names == set(all_skills())
    assert errors == {
        "ok": False,
        "skipped": False,
        "failed": True,
        "blocked": True,
        "interrupted": True,
    }


def test_run_stdio_drives_server_run_over_memory_streams(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pytest.importorskip("mcp")
    import anyio

    from gmx_agent.mcp import server as server_mod
    from gmx_agent.skills.registry import all_skills

    client_session_cls = _sdk("mcp.client.session", "ClientSession")
    create_memory_streams = _sdk("mcp.shared.memory", "create_client_server_memory_streams")
    listed: dict[str, Any] = {}

    @asynccontextmanager
    async def memory_stdio() -> AsyncIterator[tuple[Any, Any]]:
        async with create_memory_streams() as (client_streams, server_streams):

            async def drive_client() -> None:
                read_stream, write_stream = client_streams
                async with client_session_cls(read_stream, write_stream) as session:
                    await session.initialize()
                    listed["result"] = await session.list_tools()
                await write_stream.aclose()

            async with anyio.create_task_group() as tg:
                tg.start_soon(drive_client)
                yield server_streams

    monkeypatch.setattr(server_mod, "stdio_server", memory_stdio)
    server_mod.run_stdio()
    assert {tool.name for tool in listed["result"].tools} == set(all_skills())
