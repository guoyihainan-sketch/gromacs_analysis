"""Skill catalog text for NL planning prompts (ticket 23)."""

from __future__ import annotations

from gmx_agent.core.react import build_react_prompt
from gmx_agent.llm.prompting import (
    REACT_JSON_BOOLEAN_HINT,
    SKILL_CATALOG_TOKEN_BUDGET,
    build_planning_prompt,
    build_skill_catalog_text,
    estimate_token_count,
)
from gmx_agent.skills.registry import all_skills


def test_build_skill_catalog_includes_every_registered_skill_name() -> None:
    catalog = build_skill_catalog_text()
    for name in all_skills():
        assert name in catalog


def test_skill_catalog_token_estimate_within_budget() -> None:
    catalog = build_skill_catalog_text()
    assert estimate_token_count(catalog) <= SKILL_CATALOG_TOKEN_BUDGET


def test_estimate_token_count_uses_chars_over_four() -> None:
    assert estimate_token_count("abcd") == 1
    assert estimate_token_count("abcde") == 2


def test_build_planning_prompt_includes_previous_raw_output_on_retry() -> None:
    prompt = build_planning_prompt(
        "analyze trajectory",
        skill_catalog="- rmsd: ...",
        correction="skill 'bogus-skill': unknown skill",
        previous_raw_output='{"steps": [{"skill": "bogus-skill"}]}',
    )

    assert "bogus-skill" in prompt
    assert '{"steps": [{"skill": "bogus-skill"}]}' in prompt


def test_react_prompt_requires_json_boolean_literals_for_done() -> None:
    prompt = build_react_prompt(
        "analyze",
        skill_catalog="- rmsd: ...",
        history=[],
        step_number=1,
        max_steps=15,
    )

    assert REACT_JSON_BOOLEAN_HINT in prompt


def test_build_planning_prompt_omits_previous_raw_output_without_correction() -> None:
    prompt = build_planning_prompt(
        "analyze trajectory",
        skill_catalog="- rmsd: ...",
    )

    assert "previous" not in prompt.lower()
