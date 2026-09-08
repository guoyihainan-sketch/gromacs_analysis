"""Construct per-skill Params from a shared kwargs mapping."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from gmx_agent.skills.registry import get_skill


def build_params_for_skills(
    skill_names: list[str],
    kwargs: dict[str, Any],
) -> dict[str, BaseModel]:
    params_by_skill: dict[str, BaseModel] = {}
    for name in skill_names:
        skill_cls = get_skill(name)
        field_names = set(skill_cls.Params.model_fields)
        filtered = {key: value for key, value in kwargs.items() if key in field_names}
        params_by_skill[name] = skill_cls.Params(**filtered)
    return params_by_skill
