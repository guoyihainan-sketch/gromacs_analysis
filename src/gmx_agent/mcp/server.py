"""MCP SDK server wrapper. Importing this module requires the `mcp` extra."""

from __future__ import annotations

import json
from typing import Any

import anyio
from mcp.server import Server, ServerRequestContext
from mcp.server.stdio import stdio_server
from mcp.types import (
    CallToolRequestParams,
    CallToolResult,
    ListToolsResult,
    PaginatedRequestParams,
    TextContent,
    Tool,
)

from gmx_agent.core.tool_result import envelope_is_error
from gmx_agent.core.tool_schema import tool_schema_for_skill
from gmx_agent.mcp.tools import execute_skill_tool
from gmx_agent.skills.registry import all_skills


def mcp_tools() -> list[Tool]:
    tools: list[Tool] = []
    for _, skill_cls in sorted(all_skills().items()):
        schema = tool_schema_for_skill(skill_cls)
        tools.append(
            Tool(
                name=schema["name"],
                description=schema["description"],
                input_schema=schema["parameters"],
            )
        )
    return tools


async def _list_tools(
    ctx: ServerRequestContext[Any],
    params: PaginatedRequestParams | None,
) -> ListToolsResult:
    return ListToolsResult(tools=mcp_tools())


async def _call_tool(
    ctx: ServerRequestContext[Any],
    params: CallToolRequestParams,
) -> CallToolResult:
    arguments = dict(params.arguments or {})
    envelope = await anyio.to_thread.run_sync(execute_skill_tool, params.name, arguments)
    text = json.dumps(envelope, ensure_ascii=False)
    return CallToolResult(
        content=[TextContent(type="text", text=text)],
        structured_content=envelope,
        is_error=envelope_is_error(envelope.get("status")),
    )


def build_server() -> Server:
    return Server("gmx-agent", on_list_tools=_list_tools, on_call_tool=_call_tool)


def run_stdio() -> None:
    server = build_server()

    async def _run() -> None:
        async with stdio_server() as streams:
            read_stream, write_stream = streams
            await server.run(read_stream, write_stream, server.create_initialization_options())

    anyio.run(_run)


__all__ = ["build_server", "mcp_tools", "run_stdio"]
