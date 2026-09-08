"""Per-invocation CLI state, threaded through Typer's `ctx.obj`."""

from __future__ import annotations

from dataclasses import dataclass, field

from gmx_agent.config.settings import Settings


@dataclass(frozen=True)
class AppState:
    settings: Settings
    trace_id: str
    verbose: bool
    cli_overrides: dict[str, str] = field(default_factory=dict)
