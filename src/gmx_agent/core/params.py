"""Construct per-skill Params from a shared kwargs mapping."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from pydantic import BaseModel

from gmx_agent.skills.registry import get_skill


def unowned_param_names(skill_names: list[str], names: Iterable[str]) -> list[str]:
    """Param names that none of `skill_names` declare on their Params model."""
    owned: set[str] = set()
    for skill_name in skill_names:
        owned.update(get_skill(skill_name).Params.model_fields)
    return sorted({name for name in names if name not in owned})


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
