"""Natural-language plan generation with self-correction."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from gmx_agent.core.data_discovery import DiscoveredInputs
from gmx_agent.core.errors import UserInputError
from gmx_agent.core.plan import (
    PlanGenerationResult,
    UserPlan,
    UserPlanStep,
    extract_json_from_model_text,
)
from gmx_agent.llm.plan_gen import (
    MAX_NL_PLAN_ATTEMPTS,
    MAX_NL_PLAN_REPAIRS,
    apply_discovered_inputs,
    generate_user_plan_from_nl,
)
from gmx_agent.skills.registry import all_skills


def test_nl_plan_attempt_budget_matches_prd() -> None:
    assert MAX_NL_PLAN_ATTEMPTS == 3
    assert MAX_NL_PLAN_REPAIRS == 2


def _valid_plan_json(*, skill: str = "rmsd") -> str:
    payload = {
        "thought": "Check stability.",
        "trajectory": "traj.dcd",
        "topology": "topo.psf",
        "steps": [
            {
                "skill": skill,
                "params": {"demo": True},
                "rationale": "Measure backbone deviation.",
            }
        ],
    }
    return json.dumps(payload)


def test_extract_json_from_model_text_strips_markdown_fence() -> None:
    raw = extract_json_from_model_text(
        'Here is the plan:\n```json\n{"thought": "x", "steps": []}\n```\n'
    )
    assert raw == {"thought": "x", "steps": []}


def test_extract_json_from_model_text_tolerates_prose_and_trailing_comma() -> None:
    raw = extract_json_from_model_text(
        'Sure.\n{"thought": "x", "steps": [{"skill": "rmsd",},],}\nthanks'
    )
    assert raw == {"thought": "x", "steps": [{"skill": "rmsd"}]}


def test_extract_json_from_model_text_tolerates_unclosed_fence() -> None:
    raw = extract_json_from_model_text('```json\n{"thought": "x", "steps": []}')
    assert raw == {"thought": "x", "steps": []}


def test_generate_user_plan_succeeds_on_first_valid_response() -> None:
    calls: list[str] = []

    def generate(_prompt: str) -> str:
        calls.append(_prompt)
        return _valid_plan_json()

    result = generate_user_plan_from_nl(
        "check trajectory stability",
        generate=generate,
    )

    assert len(calls) == 1
    assert not result.degraded
    assert result.plan is not None
    assert result.plan.steps[0].skill == "rmsd"
    assert result.attempt_count == 1
    assert result.attempt_errors == []


def test_generate_user_plan_retries_on_invalid_skill_then_succeeds() -> None:
    calls: list[str] = []
    responses = [_valid_plan_json(skill="not-real"), _valid_plan_json()]

    def generate(_prompt: str) -> str:
        calls.append(_prompt)
        return responses[len(calls) - 1]

    result = generate_user_plan_from_nl(
        "analyze trajectory",
        generate=generate,
    )

    assert len(calls) == 2
    assert result.plan is not None
    assert result.attempt_count == 2
    assert len(result.attempt_errors) == 1
    assert "not-real" in result.attempt_errors[0]


def test_generate_user_plan_calls_stub_exactly_three_times_then_degrades() -> None:
    calls: list[str] = []

    def always_invalid(_prompt: str) -> str:
        calls.append(_prompt)
        return _valid_plan_json(skill="always-invalid-skill-name")

    result = generate_user_plan_from_nl(
        "do something",
        generate=always_invalid,
    )

    assert len(calls) == MAX_NL_PLAN_ATTEMPTS
    assert result.degraded is True
    assert result.plan is None
    assert result.attempt_count == MAX_NL_PLAN_ATTEMPTS
    assert len(result.attempt_errors) == MAX_NL_PLAN_ATTEMPTS
    known = ", ".join(sorted(all_skills()))
    assert known in (result.degradation_message or "")
    assert "3 attempts" in (result.degradation_message or "")
    assert "rmsd" in (result.degradation_message or "")


def test_generate_user_plan_feeds_structured_errors_back_into_prompt() -> None:
    prompts: list[str] = []

    def generate(prompt: str) -> str:
        prompts.append(prompt)
        if len(prompts) < MAX_NL_PLAN_ATTEMPTS:
            return _valid_plan_json(skill="bogus-skill")
        return _valid_plan_json()

    generate_user_plan_from_nl("analyze", generate=generate)

    assert "bogus-skill" in prompts[1]
    assert "unknown skill" in prompts[1].lower()


def test_generate_user_plan_feeds_previous_raw_output_back_into_prompt() -> None:
    prompts: list[str] = []
    first_raw_output = _valid_plan_json(skill="bogus-skill")
    responses = [first_raw_output, _valid_plan_json()]

    def generate(prompt: str) -> str:
        prompts.append(prompt)
        return responses[len(prompts) - 1]

    generate_user_plan_from_nl("analyze", generate=generate)

    assert first_raw_output in prompts[1]


def test_plan_generation_result_serializes_for_plan_json() -> None:
    result = PlanGenerationResult(
        plan=None,
        request="x",
        attempt_count=4,
        attempt_errors=["e1", "e2", "e3", "e4"],
        degraded=True,
        degradation_message="pick a skill",
    )
    payload = result.to_plan_json_metadata()
    assert payload["mode"] == "natural_language"
    assert payload["request"] == "x"
    assert payload["attempt_count"] == 4
    assert payload["attempt_errors"] == ["e1", "e2", "e3", "e4"]
    assert payload["degraded"] is True


def test_generate_user_plan_rejects_unparseable_json_after_all_attempts() -> None:
    calls = 0

    def bad_json(_prompt: str) -> str:
        nonlocal calls
        calls += 1
        return "not json at all"

    result = generate_user_plan_from_nl("x", generate=bad_json)

    assert calls == MAX_NL_PLAN_ATTEMPTS
    assert result.degraded is True
    assert result.plan is None


def test_user_plan_from_model_requires_steps() -> None:
    from gmx_agent.core.plan import user_plan_from_model_dict

    with pytest.raises(UserInputError, match="steps"):
        user_plan_from_model_dict(
            {
                "thought": "x",
                "trajectory": Path("t.dcd"),
                "topology": Path("t.psf"),
                "steps": [],
            }
        )


def test_generate_user_plan_overwrites_invented_paths_with_discovered() -> None:
    discovered = DiscoveredInputs(
        topology=Path("data/system.gro"),
        trajectory=Path("data/prod.xtc"),
    )

    def invent_paths(_prompt: str) -> str:
        payload = {
            "thought": "Check stability.",
            "trajectory": "invented/wrong.dcd",
            "topology": "invented/wrong.psf",
            "steps": [
                {
                    "skill": "rmsd",
                    "params": {"demo": True},
                    "rationale": "Measure backbone deviation.",
                }
            ],
        }
        return json.dumps(payload)

    result = generate_user_plan_from_nl(
        "check trajectory stability",
        generate=invent_paths,
        discovered=discovered,
    )

    assert result.plan is not None
    assert result.plan.topology == Path("data/system.gro")
    assert result.plan.trajectory == Path("data/prod.xtc")


def test_apply_discovered_inputs_overwrites_paths_and_strips_step_params() -> None:
    plan = UserPlan(
        thought="Check stability.",
        topology=Path("invented/wrong.psf"),
        trajectory=Path("invented/wrong.dcd"),
        steps=[
            UserPlanStep(
                skill="rmsd",
                params={
                    "demo": True,
                    "topology": "step/invented.psf",
                    "trajectory": "step/invented.dcd",
                },
                rationale="Measure backbone deviation.",
            )
        ],
    )
    discovered = DiscoveredInputs(
        topology=Path("data/system.gro"),
        trajectory=Path("data/prod.xtc"),
    )

    updated = apply_discovered_inputs(plan, discovered)

    assert updated.topology == Path("data/system.gro")
    assert updated.trajectory == Path("data/prod.xtc")
    assert "topology" not in updated.steps[0].params
    assert "trajectory" not in updated.steps[0].params
    assert updated.steps[0].params["demo"] is True


def test_generate_user_plan_first_prompt_contains_discovered_paths() -> None:
    discovered = DiscoveredInputs(
        topology=Path("data/system.gro"),
        trajectory=Path("data/prod.xtc"),
    )
    prompts: list[str] = []

    def generate(prompt: str) -> str:
        prompts.append(prompt)
        return _valid_plan_json()

    generate_user_plan_from_nl(
        "check trajectory stability",
        generate=generate,
        discovered=discovered,
    )

    assert prompts
    assert "data/system.gro" in prompts[0]
    assert "data/prod.xtc" in prompts[0]
