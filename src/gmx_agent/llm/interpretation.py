"""Model-generated narrative interpretation of already-computed results.

Layering boundary (FR-RPT-4): the model receives only `Metric`
values and warning strings a skill has already computed -- nothing in this
module's public functions accepts a trajectory or topology path, and no
numeric computation happens here. The model interprets numbers; it never
touches raw simulation data. `report.md`'s Metrics/Plots/Execution
metadata/Warnings sections (`core/run_directory.py`) are built entirely
without this module; only an optional fifth section reads its output.
"""

from __future__ import annotations

import threading
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from gmx_agent.config.settings import Settings
from gmx_agent.core.orchestrator import StepExecution
from gmx_agent.core.report import ReportInterpretation
from gmx_agent.core.skill import Metric


class GenerateFn(Protocol):
    def __call__(
        self,
        prompt: str,
        *,
        settings: Settings,
        timeout_s: float | None = None,
    ) -> str: ...


def _lookup_generate() -> GenerateFn:
    """Bind `client.generate` at the call, not at module import."""
    from gmx_agent.llm.client import generate

    return generate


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
    generate: GenerateFn | None = None,
    timeout_s: float | None = None,
) -> str:
    """Call the local model to interpret already-computed metrics and warnings.

    Raises whatever `generate` raises (an `LLMError` for the default
    transport) on failure or timeout -- the caller decides how to fold that
    into the report (a warning, not a missing report; see
    `build_report_interpretation` in this module).
    """
    prompt = build_interpretation_prompt(steps)
    resolved = generate if generate is not None else _lookup_generate()
    text = resolved(prompt, settings=settings, timeout_s=timeout_s)
    return text.strip()


def _generate_interpretation_bounded(
    summaries: Sequence[StepMetricsSummary],
    *,
    settings: Settings,
    generate: GenerateFn,
    timeout_s: float,
) -> str:
    """Bound a hung `generate` so a completed analysis cannot stall the process.

    `generate`'s own `timeout_s` only applies when the injectable transport
    honours it; a patched or broken transport can sleep forever. A daemon
    thread plus `Event.wait` is the hard wall-clock cap.
    """
    box: list[str | BaseException] = []
    done = threading.Event()

    def _call() -> None:
        try:
            box.append(
                generate_report_interpretation(
                    summaries,
                    settings=settings,
                    generate=generate,
                    timeout_s=timeout_s,
                )
            )
        except BaseException as exc:
            box.append(exc)
        finally:
            done.set()

    threading.Thread(target=_call, daemon=True).start()
    if not done.wait(timeout=timeout_s):
        raise TimeoutError(f"interpretation timed out after {timeout_s}s")
    outcome = box[0]
    if isinstance(outcome, BaseException):
        raise outcome
    return outcome


def build_report_interpretation(
    executions: Sequence[StepExecution],
    *,
    settings: Settings,
) -> ReportInterpretation | None:
    """The optional fifth report section (FR-RPT-4).

    Only already-computed `SkillResult.metrics`/`.warnings` are handed to
    the model (`StepMetricsSummary`) -- never a trajectory/topology path,
    and this function never touches `execution.result.artifacts` or any
    other raw-data reference. `None` here means "no reasoning service", in
    which case `write_report` adds neither a section nor a warning.
    """
    from gmx_agent.llm.availability import is_llm_available

    if not is_llm_available(settings):
        return None
    summaries = [
        StepMetricsSummary(
            skill=execution.result.skill,
            metrics=execution.result.metrics,
            warnings=execution.result.warnings,
        )
        for execution in executions
        if execution.result is not None
    ]
    if not summaries:
        return None

    timeout_s = settings.llm_interpretation_timeout_s
    try:
        text = _generate_interpretation_bounded(
            summaries,
            settings=settings,
            generate=_lookup_generate(),
            timeout_s=timeout_s,
        )
    except Exception as exc:
        return ReportInterpretation(warning=f"AI interpretation unavailable: {exc}")
    return ReportInterpretation(text=text)


__all__ = [
    "GenerateFn",
    "StepMetricsSummary",
    "build_interpretation_prompt",
    "build_report_interpretation",
    "generate_report_interpretation",
]
