"""Optional MCP server exposing each registered Skill as a tool.

Install with `uv sync --extra mcp`. Start with `gmxa-mcp` or
`python -m gmx_agent.mcp`. Tools share the CLI schema and result envelope
and execute through `core/run_lifecycle.execute_plan`.
"""

from __future__ import annotations


def main() -> None:
    try:
        import mcp  # noqa: F401
    except ImportError as exc:
        raise SystemExit(
            "The MCP extra is not installed. Install with: uv sync --extra mcp"
        ) from exc
    from gmx_agent.mcp.server import run_stdio

    run_stdio()


__all__ = ["main"]
