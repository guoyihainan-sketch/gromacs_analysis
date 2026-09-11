"""User-authored plan file schema.

Distinct from ``core.dag.ExecutionPlan`` / ``core.dag.PlanStep``, which
describe the dependency-expanded execution graph. These models mirror the
YAML a user writes before expansion. Natural-language plan generation lives
in the optional LLM package (`llm/plan_gen.py`).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field, ValidationError

from gmx_agent.core.dag import ExecutionPlan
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
    text = path.expanduser().read_text(encoding="utf-8")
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


def validate_user_plan(plan: UserPlan) -> None:
    """Reject unknown skills, duplicates, and invalid params.

    Execution Params come from ``params_for_execution_plan``; this function
    does not return a params dict.
    """
    seen: set[str] = set()
    for step in plan.steps:
        if step.skill in seen:
            raise UserInputError(
                f"duplicate skill '{step.skill}' in plan; each skill may appear at most once"
            )
        seen.add(step.skill)
        skill_cls = get_skill(step.skill)
        merged = _merged_params_for_step(plan, step)
        try:
            skill_cls.Params(**merged)
        except ValidationError as exc:
            raise UserInputError(_describe_skill_params_error(step.skill, exc)) from exc


def _requires_closure(skill_name: str) -> frozenset[str]:
    found: set[str] = set()
    stack = [skill_name]
    while stack:
        current = stack.pop()
        for dep in get_skill(current).requires:
            if dep not in found:
                found.add(dep)
                stack.append(dep)
    return frozenset(found)


def _authored_dependers(plan: UserPlan, auto_skill: str) -> list[UserPlanStep]:
    return [step for step in plan.steps if auto_skill in _requires_closure(step.skill)]


def _params_for_auto_added_skill(plan: UserPlan, auto_skill: str) -> dict[str, Any]:
    """Inputs for a DAG-inserted skill come only from the authored step(s)
    that required it. A sibling's ``demo: true`` must not leak across.
    Dependers that would feed different values into the auto-added Params
    (``demo``, ``selection``, and any other inherited field) are rejected.
    """
    dependers = _authored_dependers(plan, auto_skill)
    if not dependers:
        return {"trajectory": plan.trajectory, "topology": plan.topology}
    skill_cls = get_skill(auto_skill)
    field_names = set(skill_cls.Params.model_fields)
    materialized: list[BaseModel] = []
    for step in dependers:
        merged = _merged_params_for_step(plan, step)
        filtered = {key: value for key, value in merged.items() if key in field_names}
        try:
            materialized.append(skill_cls.Params(**filtered))
        except ValidationError as exc:
            raise UserInputError(_describe_skill_params_error(auto_skill, exc)) from exc
    first_dump = materialized[0].model_dump()
    disagree = sorted(
        key
        for key, value in first_dump.items()
        if any(other.model_dump()[key] != value for other in materialized[1:])
    )
    if disagree:
        names = ", ".join(sorted(step.skill for step in dependers))
        raise UserInputError(
            f"auto-added skill '{auto_skill}' is required by {names}, "
            f"which disagree on {', '.join(disagree)}; resolve the contradiction in the plan"
        )
    return _merged_params_for_step(plan, dependers[0])


def params_for_execution_plan(
    plan: UserPlan, execution_plan: ExecutionPlan
) -> dict[str, BaseModel]:
    """Per-skill Params for the expanded DAG, never a flattened kwargs merge."""
    user_steps = {step.skill: step for step in plan.steps}
    validated: dict[str, BaseModel] = {}
    for dag_step in execution_plan.steps:
        skill_cls = get_skill(dag_step.skill)
        user_step = user_steps.get(dag_step.skill)
        if user_step is not None:
            merged = _merged_params_for_step(plan, user_step)
        else:
            merged = _params_for_auto_added_skill(plan, dag_step.skill)
        field_names = set(skill_cls.Params.model_fields)
        filtered = {key: value for key, value in merged.items() if key in field_names}
        try:
            validated[dag_step.skill] = skill_cls.Params(**filtered)
        except ValidationError as exc:
            raise UserInputError(_describe_skill_params_error(dag_step.skill, exc)) from exc
    return validated


def rationales_by_skill(plan: UserPlan) -> dict[str, str]:
    return {step.skill: step.rationale for step in plan.steps}


_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.IGNORECASE)
_TRAILING_COMMA_RE = re.compile(r",(\s*[}\]])")


def extract_json_from_model_text(text: str) -> Any:
    """Parse JSON from raw model output, tolerating fences and surrounding prose."""
    stripped = text.strip()
    fence_match = _JSON_FENCE_RE.search(stripped)
    if fence_match:
        stripped = fence_match.group(1).strip()
    elif "```" in stripped:
        after = stripped.split("```", 1)[1]
        if after.lower().startswith("json"):
            after = after[4:]
        stripped = after.split("```", 1)[0].strip()
    starts = [index for index in (stripped.find("{"), stripped.find("[")) if index >= 0]
    if starts:
        stripped = stripped[min(starts) :]
    candidates = [stripped, _TRAILING_COMMA_RE.sub(r"\1", stripped)]
    last_error: json.JSONDecodeError | None = None
    for candidate in candidates:
        try:
            return json.loads(candidate)
        except json.JSONDecodeError as exc:
            last_error = exc
            try:
                parsed, _end = json.JSONDecoder().raw_decode(candidate)
            except json.JSONDecodeError as raw_exc:
                last_error = raw_exc
                continue
            return parsed
    assert last_error is not None
    raise UserInputError(f"model output is not valid JSON: {last_error.msg}") from last_error


def user_plan_from_model_dict(raw: dict[str, Any]) -> UserPlan:
    if not raw.get("steps"):
        raise UserInputError("model plan must include at least one step in 'steps'")
    try:
        return UserPlan.model_validate(raw)
    except ValidationError as exc:
        raise UserInputError(_describe_plan_validation_error(exc, path=Path("<model>"))) from exc


@dataclass(frozen=True)
class PlanGenerationResult:
    plan: UserPlan | None
    request: str
    attempt_count: int
    attempt_errors: list[str]
    degraded: bool
    degradation_message: str | None = None

    def to_plan_json_metadata(self) -> dict[str, object]:
        return {
            "mode": "natural_language",
            "request": self.request,
            "attempt_count": self.attempt_count,
            "attempt_errors": list(self.attempt_errors),
            "degraded": self.degraded,
            **(
                {"degradation_message": self.degradation_message}
                if self.degradation_message is not None
                else {}
            ),
        }


__all__ = [
    "PlanGenerationResult",
    "UserPlan",
    "UserPlanStep",
    "extract_json_from_model_text",
    "load_user_plan",
    "params_for_execution_plan",
    "rationales_by_skill",
    "user_plan_from_model_dict",
    "validate_user_plan",
]
