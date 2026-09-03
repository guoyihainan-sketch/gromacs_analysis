"""Skill catalog text for NL planning prompts (ticket 23)."""

from __future__ import annotations

from gmx_agent.llm.prompting import (
    SKILL_CATALOG_TOKEN_BUDGET,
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
