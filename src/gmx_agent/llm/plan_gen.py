"""Natural-language plan generation (optional LLM orchestration)."""

from __future__ import annotations

from collections.abc import Callable

from gmx_agent.core.data_discovery import DiscoveredInputs
from gmx_agent.core.errors import UserInputError
from gmx_agent.core.plan import (
    PlanGenerationResult,
    UserPlan,
    extract_json_from_model_text,
    user_plan_from_model_dict,
    validate_user_plan,
)
from gmx_agent.llm.prompting import build_planning_prompt, build_skill_catalog_text
from gmx_agent.skills.registry import all_skills

MAX_NL_PLAN_REPAIRS = 2
MAX_NL_PLAN_ATTEMPTS = 3  # first try + MAX_NL_PLAN_REPAIRS

GenerateText = Callable[[str], str]


def _degradation_message_listing_skills() -> str:
    known = ", ".join(sorted(all_skills()))
    return (
        "Could not produce a valid plan after "
        f"{MAX_NL_PLAN_ATTEMPTS} attempts. "
        f"Choose one or more registered skills and retry: {known}"
    )


def apply_discovered_inputs(plan: UserPlan, discovered: DiscoveredInputs) -> UserPlan:
    """Return a new UserPlan with topology/trajectory forced to discovered paths.

    Strip topology/trajectory keys from each step.params so step-level invented
    paths cannot override.
    """
    stripped_steps = [
        step.model_copy(
            update={
                "params": {
                    key: value
                    for key, value in step.params.items()
                    if key not in {"topology", "trajectory"}
                }
            }
        )
        for step in plan.steps
    ]
    return plan.model_copy(
        update={
            "topology": discovered.topology,
            "trajectory": discovered.trajectory,
            "steps": stripped_steps,
        }
    )


def generate_user_plan_from_nl(
    request: str,
    *,
    generate: GenerateText,
    skill_catalog: str | None = None,
    discovered: DiscoveredInputs | None = None,
) -> PlanGenerationResult:
    """Generate a ``UserPlan`` from natural language with bounded self-correction."""
    catalog = skill_catalog if skill_catalog is not None else build_skill_catalog_text()
    attempt_errors: list[str] = []
    correction: str | None = None
    previous_raw_output: str | None = None
    data_context: str | None = None
    if discovered is not None:
        index_line = (
            f"index: {discovered.index}" if discovered.index is not None else "index: (none)"
        )
        data_context = "\n".join(
            [
                "Discovered inputs from --data-dir (you MUST use these exact paths):",
                f"topology: {discovered.topology}",
                f"trajectory: {discovered.trajectory}",
                index_line,
                "Do not invent other topology/trajectory paths.",
                "Prefer acceptance skills when they fit the goal: "
                "rmsd, rmsf, gyrate, hbond, and pca/fel when basins/PCA are requested.",
                "Never emit shell commands, package installs, or file deletions.",
            ]
        )

    for attempt in range(1, MAX_NL_PLAN_ATTEMPTS + 1):
        prompt = build_planning_prompt(
            request,
            skill_catalog=catalog,
            correction=correction,
            previous_raw_output=previous_raw_output,
            data_context=data_context,
        )
        raw_text = generate(prompt)
        try:
            raw_dict = extract_json_from_model_text(raw_text)
            if not isinstance(raw_dict, dict):
                raise UserInputError("model output must be a JSON object")
            if discovered is not None:
                raw_dict["topology"] = str(discovered.topology)
                raw_dict["trajectory"] = str(discovered.trajectory)
            plan = user_plan_from_model_dict(raw_dict)
            if discovered is not None:
                plan = apply_discovered_inputs(plan, discovered)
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
    "MAX_NL_PLAN_REPAIRS",
    "apply_discovered_inputs",
    "generate_user_plan_from_nl",
]
