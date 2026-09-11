"""`gmxa config` command surface -- inspect resolved settings and provenance."""

from __future__ import annotations

import typer

from gmx_agent.cli.errors import report_and_exit
from gmx_agent.cli.state import AppState
from gmx_agent.config.settings import ResolvedSettings, Settings, resolve_settings
from gmx_agent.core.errors import UserInputError

config_app = typer.Typer(no_args_is_help=True, add_completion=False)


def format_config_show(resolved: ResolvedSettings) -> str:
    dumped = resolved.settings.model_dump(mode="json")
    lines: list[str] = []
    for name in Settings.model_fields:
        source = resolved.sources[name]
        lines.append(f"{name}={dumped[name]}")
        lines.append(f"  source: {source.layer} ({source.origin})")
    return "\n".join(lines)


def parse_set_options(items: list[str]) -> dict[str, str]:
    overrides: dict[str, str] = {}
    for item in items:
        if "=" not in item:
            raise UserInputError(f"Invalid configuration - CLI --set {item!r} must be KEY=VALUE")
        key, value = item.split("=", 1)
        if not key:
            raise UserInputError(
                "Invalid configuration - CLI --set requires a setting name before '='"
            )
        overrides[key] = value
    return overrides


@config_app.command("show")
def config_show(
    ctx: typer.Context,
) -> None:
    """Print each setting's effective value and which layer supplied it."""
    state: AppState = ctx.obj
    try:
        resolved = resolve_settings(cli_overrides=state.cli_overrides)
    except typer.Exit:
        raise
    except Exception as exc:
        report_and_exit(exc, trace_id=state.trace_id, verbose=state.verbose)
        return
    typer.echo(format_config_show(resolved))
