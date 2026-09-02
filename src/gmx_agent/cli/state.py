"""Per-invocation CLI state, threaded through Typer's `ctx.obj`."""

from __future__ import annotations

from dataclasses import dataclass

from gmx_agent.config.settings import Settings


@dataclass(frozen=True)
class AppState:
    settings: Settings
    trace_id: str
    verbose: bool
