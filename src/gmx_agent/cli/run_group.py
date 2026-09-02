"""Custom Typer group: route ``gmxa run rmsd rmsf`` to the multi-skill handler."""

from __future__ import annotations

from typing import Any

from typer.core import TyperGroup


class RunSkillGroup(TyperGroup):
    """Dispatch two or more consecutive skill names to ``_multi``."""

    def resolve_command(self, ctx: Any, args: list[str]) -> tuple[str | None, Any, list[str]]:
        if not args:
            return super().resolve_command(ctx, args)

        from gmx_agent.skills.registry import all_skills

        known = set(all_skills())
        skill_count = 0
        for arg in args:
            if arg.startswith("-"):
                break
            if arg not in known:
                break
            skill_count += 1

        if skill_count >= 2:
            cmd = self.get_command(ctx, "_multi")
            if cmd is not None:
                return "_multi", cmd, args

        return super().resolve_command(ctx, args)
