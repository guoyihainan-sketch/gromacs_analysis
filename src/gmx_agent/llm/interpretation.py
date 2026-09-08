"""Model-generated narrative interpretation of already-computed results.

Layering boundary (ticket 26, FR-RPT-4): the model receives only `Metric`
values and warning strings a skill has already computed -- nothing in this
module's public functions accepts a trajectory or topology path, and no
numeric computation happens here. The model interprets numbers; it never
touches raw simulation data. `report.md`'s Metrics/Plots/Execution
metadata/Warnings sections (`core/run_directory.py`) are built entirely
without this module; only an optional fifth section reads its output.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from gmx_agent.config.settings import Settings
from gmx_agent.core.skill import Metric
from gmx_agent.llm.client import generate as default_generate

GenerateFn = Callable[..., str]


@dataclass(frozen=True)
class StepMetricsSummary:
    """One skill's already-computed metrics and warnings -- the model's only input."""

    skill: str
    metrics: dict[str, Metric]
    warnings: Sequence[str]


def build_interpretation_prompt(steps: Sequence[StepMetricsSummary]) -> str:
    """Deterministic prompt text: metric values and warnings only, no raw data."""
    lines = [
        "You are summarizing molecular dynamics analysis results for a scientist.",
        "The numeric values and warnings below were computed by deterministic "
        "code; trust them completely and do not invent numbers not listed here.",
        "Write a short (2-4 sentence) narrative interpretation of what these "
        "results suggest about the simulated system. Plain prose, no markdown "
        "headers, no bullet points.",
        "",
    ]
    for step in steps:
        lines.append(f"## {step.skill}")
        for name, metric in step.metrics.items():
            lines.append(f"- {name}: {metric.render()}")
        for warning in step.warnings:
            lines.append(f"- warning: {warning}")
        lines.append("")
    return "\n".join(lines)


def generate_report_interpretation(
    steps: Sequence[StepMetricsSummary],
    *,
    settings: Settings,
    generate: GenerateFn = default_generate,
    timeout_s: float | None = None,
) -> str:
    """Call the local model to interpret already-computed metrics and warnings.

    Raises whatever `generate` raises (an `LLMError` for the default
    transport) on failure or timeout -- the caller decides how to fold that
    into the report (a warning, not a missing report; see
    `core.run_directory.build_report_interpretation`).
    """
    prompt = build_interpretation_prompt(steps)
    text = generate(prompt, settings=settings, timeout_s=timeout_s)
    return text.strip()


__all__ = [
    "GenerateFn",
    "StepMetricsSummary",
    "build_interpretation_prompt",
    "generate_report_interpretation",
]
