"""Natural-language plan generation (optional LLM orchestration)."""

from __future__ import annotations

from collections.abc import Callable

from gmx_agent.core.errors import UserInputError
from gmx_agent.core.plan import (
    PlanGenerationResult,
    extract_json_from_model_text,
    user_plan_from_model_dict,
    validate_user_plan,
)
from gmx_agent.llm.prompting import build_planning_prompt, build_skill_catalog_text
from gmx_agent.skills.registry import all_skills

MAX_NL_PLAN_ATTEMPTS = 4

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
    "generate_user_plan_from_nl",
]
