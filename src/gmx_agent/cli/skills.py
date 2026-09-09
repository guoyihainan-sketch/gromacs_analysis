"""The `gmxa skills list` / `gmxa skills show <name>` command group.

Both commands read the registry (`skills/registry.py`) and each skill's
parsed `SKILL.md` manifest (`core/manifest.py`); neither touches a backend
or creates a run directory, so unlike `gmxa run <skill>` these never fail on
a missing dataset.
"""

from __future__ import annotations

import json
from typing import Annotated

import typer
from pydantic_core import PydanticUndefined

from gmx_agent.cli.errors import report_and_exit
from gmx_agent.cli.state import AppState
from gmx_agent.core.errors import UserInputError
from gmx_agent.core.manifest import load_manifest_for_skill
from gmx_agent.core.tool_schema import tool_schema_for_skill
from gmx_agent.skills.discovery import failed_entrypoint_skills
from gmx_agent.skills.registry import all_skills, get_skill

skills_app = typer.Typer(
    no_args_is_help=True,
    help="Inspect the registered analysis skills.",
)

_OUTPUT_HELP = "Output format: text (default, human-readable) or json (tool schema)."


def _require_output_format(output: str) -> str:
    if output not in {"text", "json"}:
        raise UserInputError(f"unknown output format {output!r}; expected 'text' or 'json'")
    return output


@skills_app.command("list")
def list_skills(
    ctx: typer.Context,
    output: Annotated[str, typer.Option("--output", help=_OUTPUT_HELP)] = "text",
) -> None:
    """List every registered skill, its summary, and its validation status."""
    state: AppState = ctx.obj
    try:
        output_format = _require_output_format(output)
        skills = sorted(all_skills().items())
        if output_format == "json":
            payload = {"skills": [tool_schema_for_skill(skill_cls) for _, skill_cls in skills]}
            typer.echo(json.dumps(payload, indent=2))
        else:
            for name, skill_cls in skills:
                manifest = load_manifest_for_skill(skill_cls)
                typer.echo(f"{name}\t{manifest.summary}\t[{manifest.validation}]")
        for failure in failed_entrypoint_skills():
            typer.echo(
                f"WARNING: third-party skill '{failure.name}' failed to load: {failure.reason}",
                err=output_format == "json",
            )
    except typer.Exit:
        raise
    except Exception as exc:
        report_and_exit(exc, trace_id=state.trace_id, verbose=state.verbose)


@skills_app.command("show")
def show_skill(
    ctx: typer.Context,
    name: str,
    output: Annotated[str, typer.Option("--output", help=_OUTPUT_HELP)] = "text",
) -> None:
    """Show one skill's description and parameter table."""
    state: AppState = ctx.obj
    try:
        output_format = _require_output_format(output)
        skill_cls = get_skill(name)
        if output_format == "json":
            typer.echo(json.dumps(tool_schema_for_skill(skill_cls), indent=2))
            return
        manifest = load_manifest_for_skill(skill_cls)

        # `manifest.body` is the markdown after the frontmatter, which by
        # convention already opens with its own `# <name>` heading -- so
        # only fall back to printing one here when the body is empty.
        if manifest.body:
            typer.echo(manifest.body)
        else:
            typer.echo(f"# {name}")
            typer.echo("")
            typer.echo(skill_cls.description)
        typer.echo("")
        typer.echo(f"requires: {', '.join(manifest.requires) or '(none)'}")
        typer.echo(f"produces: {', '.join(manifest.produces) or '(none)'}")
        typer.echo(f"validation: {manifest.validation}")
        typer.echo("")
        typer.echo("Parameters:")
        for field_name, field_info in skill_cls.Params.model_fields.items():
            default = None if field_info.default is PydanticUndefined else field_info.default
            cli_flag = f"--{field_name.replace('_', '-')}"
            typer.echo(f"  {cli_flag} (default: {default!r}): {field_info.description}")
    except typer.Exit:
        raise
    except Exception as exc:
        report_and_exit(exc, trace_id=state.trace_id, verbose=state.verbose)


__all__ = ["skills_app"]
