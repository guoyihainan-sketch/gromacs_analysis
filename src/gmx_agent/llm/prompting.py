"""Prompt construction helpers for optional LLM orchestration."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from pydantic.fields import FieldInfo

from gmx_agent.skills.registry import all_skills

# Chosen as a conservative ceiling for injected skill-catalog text in NL planning
# prompts (~2000 tokens ≈ 8000 characters at chars/4 heuristic). Not from an
# external specification; adjust if the registry grows materially.
SKILL_CATALOG_TOKEN_BUDGET = 2000

REACT_JSON_BOOLEAN_HINT = (
    'Use JSON boolean literals true and false for "done" — not strings like "false".'
)


def estimate_token_count(text: str) -> int:
    """Rough token estimate without external tokenizer dependencies."""
    if not text:
        return 0
    return (len(text) + 3) // 4


def _format_field_type(annotation: Any) -> str:
    if hasattr(annotation, "__name__"):
        return str(annotation.__name__)
    return str(annotation).replace("typing.", "")


def _summarize_params_model(params_cls: type[Any]) -> str:
    lines: list[str] = []
    for name, field in params_cls.model_fields.items():
        info: FieldInfo = field
        type_name = _format_field_type(info.annotation)
        default = info.default
        default_repr = "required" if info.is_required() else repr(default)
        description = info.description or ""
        if description:
            lines.append(f"    - {name}: {type_name} = {default_repr} — {description}")
        else:
            lines.append(f"    - {name}: {type_name} = {default_repr}")
    return "\n".join(lines)


def build_skill_catalog_text() -> str:
    """Deterministic catalog of registered skills for NL planning prompts."""
    sections: list[str] = []
    for name in sorted(all_skills()):
        skill_cls = all_skills()[name]
        params_summary = _summarize_params_model(skill_cls.Params)
        requires = ", ".join(skill_cls.requires) if skill_cls.requires else "(none)"
        sections.append(
            "\n".join(
                [
                    f"- {name}: {skill_cls.description}",
                    f"  requires: {requires}",
                    "  params:",
                    params_summary,
                ]
            )
        )
    return "\n".join(sections)


def _join_dropping_oversized_optional(
    required: Sequence[str], optional_blocks: Sequence[Sequence[str]]
) -> str:
    """Keep required text; drop leading optional blocks only when those blocks
    are what push the prompt over `SKILL_CATALOG_TOKEN_BUDGET`.

    The skill catalog alone may already approach the budget, so a small retry
    correction must not be discarded just to chase a full-prompt ceiling.
    """
    blocks = [list(block) for block in optional_blocks]
    while blocks:
        parts = [*required]
        for block in blocks:
            parts.extend(block)
        text = "\n".join(parts)
        optional_text = "\n".join(line for block in blocks for line in block)
        required_text = "\n".join(required)
        if estimate_token_count(text) <= SKILL_CATALOG_TOKEN_BUDGET:
            return text
        if estimate_token_count(optional_text) <= estimate_token_count(required_text):
            return text
        blocks.pop(0)
    return "\n".join(required)


def build_planning_prompt(
    request: str,
    *,
    skill_catalog: str,
    correction: str | None = None,
    previous_raw_output: str | None = None,
) -> str:
    """Compose the NL planning prompt sent to the model."""
    required = [
        "You are a molecular dynamics analysis planner.",
        "Return ONLY valid JSON (no prose) matching this schema:",
        "{",
        '  "thought": "brief reasoning",',
        '  "trajectory": "path/to/trajectory",',
        '  "topology": "path/to/topology",',
        '  "steps": [',
        "    {",
        '      "skill": "<registered skill name>",',
        '      "params": { ... skill-specific params ... },',
        '      "rationale": "why this step"',
        "    }",
        "  ]",
        "}",
        "",
        "Registered skills and their parameters:",
        skill_catalog,
        "",
        f"User request: {request}",
    ]
    optional: list[list[str]] = []
    if previous_raw_output:
        optional.append(["", "Your previous raw output was:", previous_raw_output])
    if correction:
        optional.append(["", "Your previous output failed validation. Fix it.", correction])
    return _join_dropping_oversized_optional(required, optional)


def build_chat_prompt(
    message: str,
    *,
    session_context: str,
    skill_catalog: str,
    recent_messages: Sequence[tuple[str, str]] = (),
) -> str:
    """Compose one interactive-chat turn's prompt (ticket 24).

    Unlike `build_planning_prompt` (ticket 23's one-shot NL planning), this
    injects `session_context` -- the session's structured state (current
    trajectory/topology, completed capabilities, produced artifacts, run
    directory; see `core.session.ChatSession.to_prompt_context`) -- so the
    model can resolve a reference the user leaves out ("now also compute
    hydrogen bonds") without replaying the full conversation, which would
    spend a disproportionate share of a local model's tight context budget
    on tokens that do not change turn to turn. `recent_messages` is a small,
    separately bounded window included only to preserve conversational tone;
    it is not what resolves the omitted reference -- `session_context` is.
    """
    required_prefix = [
        "You are a molecular dynamics analysis assistant running in an interactive session.",
        "Return ONLY valid JSON (no prose) matching this schema:",
        "{",
        '  "thought": "brief reasoning",',
        '  "trajectory": "path/to/trajectory",',
        '  "topology": "path/to/topology",',
        '  "steps": [',
        "    {",
        '      "skill": "<registered skill name>",',
        '      "params": { ... skill-specific params ... },',
        '      "rationale": "why this step"',
        "    }",
        "  ]",
        "}",
        "",
        "If the user's message does not mention a trajectory or topology, reuse the",
        "current_trajectory / current_topology values from the session state below --",
        "do not invent a different path and do not leave the field blank.",
        "",
        session_context,
        "",
        "Registered skills and their parameters:",
        skill_catalog,
    ]
    kept = list(recent_messages)
    while True:
        parts = list(required_prefix)
        if kept:
            parts.extend(["", "Recent conversation (most recent last, kept only for tone):"])
            parts.extend(f"  {role}: {text}" for role, text in kept)
        parts.extend(["", f"User message: {message}"])
        text = "\n".join(parts)
        if estimate_token_count(text) <= SKILL_CATALOG_TOKEN_BUDGET or not kept:
            return text
        kept.pop(0)


__all__ = [
    "REACT_JSON_BOOLEAN_HINT",
    "SKILL_CATALOG_TOKEN_BUDGET",
    "build_chat_prompt",
    "build_planning_prompt",
    "build_skill_catalog_text",
    "estimate_token_count",
]
