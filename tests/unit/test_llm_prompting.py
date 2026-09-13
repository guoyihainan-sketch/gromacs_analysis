"""Skill catalog text for NL planning prompts."""

from __future__ import annotations

import gmx_agent.skills  # noqa: F401 -- register built-in skills
from gmx_agent.core.react import ReactStepRecord
from gmx_agent.llm.prompting import (
    REACT_JSON_BOOLEAN_HINT,
    SKILL_CATALOG_TOKEN_BUDGET,
    build_chat_prompt,
    build_planning_prompt,
    build_react_prompt,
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


def test_build_planning_prompt_includes_data_context() -> None:
    prompt = build_planning_prompt(
        "analyze trajectory",
        skill_catalog="- rmsd: ...",
        data_context="topology: /tmp/a.gro",
    )

    assert "topology: /tmp/a.gro" in prompt


def test_build_planning_prompt_mentions_two_repairs() -> None:
    prompt = build_planning_prompt(
        "analyze trajectory",
        skill_catalog="- rmsd: ...",
    )

    assert "2 repairs" in prompt


def test_build_chat_prompt_truncates_recent_messages_to_token_budget() -> None:
    huge = "x" * (SKILL_CATALOG_TOKEN_BUDGET * 4)
    prompt = build_chat_prompt(
        "analyze",
        session_context="session-state",
        skill_catalog="- rmsd: RMSD",
        recent_messages=[
            ("user", huge),
            ("assistant", huge),
            ("user", "keep-newest"),
        ],
    )

    assert estimate_token_count(prompt) <= SKILL_CATALOG_TOKEN_BUDGET
    assert "keep-newest" in prompt
    assert huge not in prompt


def test_build_planning_prompt_truncates_previous_output_to_token_budget() -> None:
    huge = "y" * (SKILL_CATALOG_TOKEN_BUDGET * 4)
    prompt = build_planning_prompt(
        "analyze trajectory",
        skill_catalog="- rmsd: RMSD",
        correction="skill 'bogus': unknown skill",
        previous_raw_output=huge,
    )

    assert estimate_token_count(prompt) <= SKILL_CATALOG_TOKEN_BUDGET
    assert huge not in prompt


def test_build_react_prompt_drops_oversized_catalog() -> None:
    huge = "x" * (SKILL_CATALOG_TOKEN_BUDGET * 4)
    prompt = build_react_prompt(
        "analyze",
        skill_catalog=huge,
        history=[],
        step_number=1,
        max_steps=15,
    )

    assert huge in prompt
    assert "Registered skills and their parameters:" in prompt
    assert "analyze" in prompt


def test_build_react_prompt_drops_oversized_history() -> None:
    huge = "y" * (SKILL_CATALOG_TOKEN_BUDGET * 4)
    history = [
        ReactStepRecord(
            step=1,
            raw_output="",
            action="finish",
            skill=None,
            params=None,
            rationale=None,
            status="declared_done",
            summary=huge,
        )
    ]
    prompt = build_react_prompt(
        "analyze",
        skill_catalog="- rmsd: RMSD",
        history=history,
        step_number=2,
        max_steps=15,
    )

    assert huge not in prompt
    assert "analyze" in prompt
