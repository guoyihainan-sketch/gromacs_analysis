"""User-authored plan file schema (ticket 22) and NL generation (ticket 23).

Distinct from ``core.dag.ExecutionPlan`` / ``core.dag.PlanStep``, which
describe the dependency-expanded execution graph. These models mirror the
YAML a user writes before expansion.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field, ValidationError

from gmx_agent.core.errors import UserInputError
from gmx_agent.llm.prompting import build_planning_prompt, build_skill_catalog_text
from gmx_agent.skills.registry import all_skills, get_skill

MAX_NL_PLAN_ATTEMPTS = 4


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


_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.IGNORECASE)


def extract_json_from_model_text(text: str) -> Any:
    """Parse JSON from raw model output, tolerating markdown fences."""
    stripped = text.strip()
    fence_match = _JSON_FENCE_RE.search(stripped)
    if fence_match:
        stripped = fence_match.group(1).strip()
    try:
        return json.loads(stripped)
    except json.JSONDecodeError as exc:
        raise UserInputError(f"model output is not valid JSON: {exc.msg}") from exc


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


GenerateText = Callable[[str], str]


def _degradation_message_listing_skills() -> str:
    known = ", ".join(sorted(all_skills()))
    return (
        "Could not produce a valid plan after "
        f"{MAX_NL_PLAN_ATTEMPTS} attempts. "
        f"Choose one or more registered skills and retry: {known}"
    )


def generate_user_plan_from_nl(
    request: str,
    *,
    generate: GenerateText,
    skill_catalog: str | None = None,
) -> PlanGenerationResult:
    """Generate a ``UserPlan`` from natural language with bounded self-correction."""
    catalog = skill_catalog if skill_catalog is not None else build_skill_catalog_text()
    attempt_errors: list[str] = []
    correction: str | None = None
    previous_raw_output: str | None = None

    for attempt in range(1, MAX_NL_PLAN_ATTEMPTS + 1):
        prompt = build_planning_prompt(
            request,
            skill_catalog=catalog,
            correction=correction,
            previous_raw_output=previous_raw_output,
        )
        raw_text = generate(prompt)
        try:
            raw_dict = extract_json_from_model_text(raw_text)
            if not isinstance(raw_dict, dict):
                raise UserInputError("model output must be a JSON object")
            plan = user_plan_from_model_dict(raw_dict)
            validate_user_plan(plan)
            return PlanGenerationResult(
                plan=plan,
                request=request,
                attempt_count=attempt,
                attempt_errors=attempt_errors,
                degraded=False,
            )
        except UserInputError as exc:
            message = str(exc)
            attempt_errors.append(message)
            correction = message
            previous_raw_output = raw_text

    return PlanGenerationResult(
        plan=None,
        request=request,
        attempt_count=MAX_NL_PLAN_ATTEMPTS,
        attempt_errors=attempt_errors,
        degraded=True,
        degradation_message=_degradation_message_listing_skills(),
    )


__all__ = [
    "MAX_NL_PLAN_ATTEMPTS",
    "PlanGenerationResult",
    "UserPlan",
    "UserPlanStep",
    "extract_json_from_model_text",
    "generate_user_plan_from_nl",
    "load_user_plan",
    "merged_run_kwargs",
    "rationales_by_skill",
    "user_plan_from_model_dict",
    "validate_user_plan",
]
