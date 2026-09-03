"""Prompt construction helpers for optional LLM orchestration."""

from __future__ import annotations

from typing import Any

from pydantic.fields import FieldInfo

from gmx_agent.skills.registry import all_skills

# Chosen as a conservative ceiling for injected skill-catalog text in NL planning
# prompts (~2000 tokens ≈ 8000 characters at chars/4 heuristic). Not from an
# external specification; adjust if the registry grows materially.
SKILL_CATALOG_TOKEN_BUDGET = 2000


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


def build_planning_prompt(
    request: str,
    *,
    skill_catalog: str,
    correction: str | None = None,
    previous_raw_output: str | None = None,
) -> str:
    """Compose the NL planning prompt sent to the model."""
    parts = [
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
    if correction:
        parts.extend(
            [
                "",
                "Your previous output failed validation. Fix it.",
                correction,
            ]
        )
        if previous_raw_output:
            parts.extend(
                [
                    "",
                    "Your previous raw output was:",
                    previous_raw_output,
                ]
            )
    return "\n".join(parts)


__all__ = [
    "SKILL_CATALOG_TOKEN_BUDGET",
    "build_planning_prompt",
    "build_skill_catalog_text",
    "estimate_token_count",
]
