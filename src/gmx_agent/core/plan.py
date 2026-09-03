"""User-authored plan file schema (ticket 22).

Distinct from ``core.dag.ExecutionPlan`` / ``core.dag.PlanStep``, which
describe the dependency-expanded execution graph. These models mirror the
YAML a user writes before expansion.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field, ValidationError

from gmx_agent.core.errors import UserInputError
from gmx_agent.skills.registry import get_skill


class UserPlanStep(BaseModel):
    skill: str
    params: dict[str, Any] = Field(default_factory=dict)
    rationale: str


class UserPlan(BaseModel):
    trajectory: Path
    topology: Path
    steps: list[UserPlanStep]
    thought: str


def load_user_plan(path: Path) -> UserPlan:
    text = path.expanduser().read_text()
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise UserInputError(f"plan file is not valid YAML: {path}") from exc
    if not isinstance(raw, dict):
        raise UserInputError(f"plan file must be a YAML mapping: {path}")
    try:
        return UserPlan.model_validate(raw)
    except ValidationError as exc:
        raise UserInputError(_describe_plan_validation_error(exc, path=path)) from exc


def _describe_plan_validation_error(exc: ValidationError, *, path: Path) -> str:
    parts: list[str] = []
    for error in exc.errors():
        loc = ".".join(str(part) for part in error["loc"]) or "<root>"
        parts.append(f"{path}: field '{loc}': {error['msg']}")
    return "; ".join(parts)


def _describe_skill_params_error(skill_name: str, exc: ValidationError) -> str:
    parts: list[str] = []
    for error in exc.errors():
        loc = ".".join(str(part) for part in error["loc"]) or "<root>"
        parts.append(f"skill '{skill_name}', field '{loc}': {error['msg']}")
    return "; ".join(parts)


def _merged_params_for_step(plan: UserPlan, step: UserPlanStep) -> dict[str, Any]:
    merged: dict[str, Any] = {
        "trajectory": plan.trajectory,
        "topology": plan.topology,
    }
    merged.update(step.params)
    return merged


def validate_user_plan(plan: UserPlan) -> dict[str, BaseModel]:
    """Validate skills and params; return validated Params models keyed by skill."""
    validated: dict[str, BaseModel] = {}
    for step in plan.steps:
        skill_cls = get_skill(step.skill)
        merged = _merged_params_for_step(plan, step)
        try:
            validated[step.skill] = skill_cls.Params(**merged)
        except ValidationError as exc:
            raise UserInputError(_describe_skill_params_error(step.skill, exc)) from exc
    return validated


def merged_run_kwargs(plan: UserPlan) -> dict[str, Any]:
    """Keyword arguments shared across all skills in an expanded execution plan."""
    merged: dict[str, Any] = {
        "trajectory": plan.trajectory,
        "topology": plan.topology,
    }
    for step in plan.steps:
        merged.update(step.params)
    return merged


def rationales_by_skill(plan: UserPlan) -> dict[str, str]:
    return {step.skill: step.rationale for step in plan.steps}


__all__ = [
    "UserPlan",
    "UserPlanStep",
    "load_user_plan",
    "merged_run_kwargs",
    "rationales_by_skill",
    "validate_user_plan",
]
