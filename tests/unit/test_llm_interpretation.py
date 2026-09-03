"""Model-generated report interpretation seam (ticket 26).

Layering under test: the model receives only already-computed `Metric`
values and warning strings -- never a trajectory/topology path, and never
anything it could use to recompute a number itself.
"""

from __future__ import annotations

import inspect

import pytest

from gmx_agent.config.settings import Settings
from gmx_agent.core.errors import LLMError
from gmx_agent.core.skill import Metric, MetricKind
from gmx_agent.llm.interpretation import (
    StepMetricsSummary,
    build_interpretation_prompt,
    generate_report_interpretation,
)


def test_interpretation_functions_take_no_trajectory_or_topology_parameters() -> None:
    for func in (build_interpretation_prompt, generate_report_interpretation):
        param_names = set(inspect.signature(func).parameters)
        assert "trajectory" not in param_names
        assert "topology" not in param_names


def test_build_interpretation_prompt_includes_metric_values_and_warnings() -> None:
    steps = [
        StepMetricsSummary(
            skill="rmsd",
            metrics={
                "rmsd_mean": Metric(value=0.437884, unit="nm", kind=MetricKind.FLOAT),
                "converged": Metric(value=0.0, kind=MetricKind.BOOLEAN),
            },
            warnings=["PBC artifact detected, run gmx trjconv"],
        )
    ]

    prompt = build_interpretation_prompt(steps)

    assert "rmsd" in prompt
    assert "0.437884" in prompt
    assert "nm" in prompt
    assert "PBC artifact detected, run gmx trjconv" in prompt


def test_generate_report_interpretation_calls_injected_generate_and_strips_result() -> None:
    steps = [
        StepMetricsSummary(
            skill="rmsd",
            metrics={"rmsd_mean": Metric(value=0.437884, unit="nm")},
            warnings=[],
        )
    ]
    captured: dict[str, object] = {}

    def fake_generate(prompt: str, *, settings: Settings, timeout_s: float | None = None) -> str:
        captured["prompt"] = prompt
        captured["settings"] = settings
        return "  RMSD stabilizes after 20 ns.  \n"

    settings = Settings()
    text = generate_report_interpretation(steps, settings=settings, generate=fake_generate)

    assert text == "RMSD stabilizes after 20 ns."
    assert captured["settings"] is settings
    assert "rmsd_mean" in str(captured["prompt"])


def test_generate_report_interpretation_propagates_llm_error() -> None:
    steps = [StepMetricsSummary(skill="rmsd", metrics={}, warnings=[])]

    def failing_generate(prompt: str, *, settings: Settings, timeout_s: float | None = None) -> str:
        raise LLMError("Cannot reach Ollama at http://localhost:11434")

    with pytest.raises(LLMError):
        generate_report_interpretation(steps, settings=Settings(), generate=failing_generate)
