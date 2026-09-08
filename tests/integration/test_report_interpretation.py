"""Integration: `report.md`'s optional model-generated Interpretation
section (ticket 26, FR-RPT-4).

Follows the injectable-LLM convention already used by `cli/plan.py`'s tests
(`gmx_agent.llm.availability.is_llm_available` / `gmx_agent.llm.client.generate`
monkeypatched directly, no real Ollama server).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from typer.testing import CliRunner

from gmx_agent.cli.main import app
from gmx_agent.core.errors import LLMError

pytest.importorskip("MDAnalysisTests")

runner = CliRunner()


@pytest.fixture(autouse=True)
def _run_root_under_tmp_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GMXA_RUN_ROOT", str(tmp_path / "runs"))


def _single_run_directory(run_root: Path) -> Path:
    children = [path for path in run_root.iterdir() if path.is_dir()]
    assert len(children) == 1
    return children[0]


def test_report_includes_marked_interpretation_section_when_llm_available(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr("gmx_agent.llm.availability.is_llm_available", lambda _settings: True)

    def fake_generate(prompt: str, *, settings: object, timeout_s: float | None = None) -> str:
        assert "rmsd_mean" in prompt
        return "RMSD converges after 20 ns; the system is broadly stable."

    monkeypatch.setattr("gmx_agent.llm.client.generate", fake_generate)

    result = runner.invoke(app, ["run", "rmsd", "--demo"])
    assert result.exit_code == 0, result.output

    run_dir = _single_run_directory(tmp_path / "runs")
    report = (run_dir / "report.md").read_text()

    assert "## Interpretation" in report
    assert "<!-- AI-GENERATED -->" in report
    assert "<!-- /AI-GENERATED -->" in report
    assert "RMSD converges after 20 ns; the system is broadly stable." in report
    assert "not a scientific conclusion" in report.lower()


def test_report_has_no_interpretation_section_when_llm_unavailable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr("gmx_agent.llm.availability.is_llm_available", lambda _settings: False)

    def _fail_if_called(prompt: str, **_kwargs: object) -> str:
        raise AssertionError("generate() must not be called when the LLM is unavailable")

    monkeypatch.setattr("gmx_agent.llm.client.generate", _fail_if_called)

    result = runner.invoke(app, ["run", "rmsd", "--demo"])
    assert result.exit_code == 0, result.output

    run_dir = _single_run_directory(tmp_path / "runs")
    report = (run_dir / "report.md").read_text()

    assert "## Interpretation" not in report
    assert "AI-GENERATED" not in report


def test_report_still_generates_with_a_warning_when_the_model_call_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr("gmx_agent.llm.availability.is_llm_available", lambda _settings: True)

    def failing_generate(prompt: str, **_kwargs: object) -> str:
        raise LLMError("Cannot reach Ollama at http://127.0.0.1:11434")

    monkeypatch.setattr("gmx_agent.llm.client.generate", failing_generate)

    result = runner.invoke(app, ["run", "rmsd", "--demo"])
    assert result.exit_code == 0, result.output

    run_dir = _single_run_directory(tmp_path / "runs")
    report = (run_dir / "report.md").read_text()

    assert "## Interpretation" not in report
    assert "AI-GENERATED" not in report
    assert "## Warnings" in report
    assert "interpretation" in report.lower()
    assert "Cannot reach Ollama" in report


def _metrics_rows(report: str) -> set[str]:
    section = report.split("## Metrics", 1)[1].split("## Plots", 1)[0]
    return {line for line in section.splitlines() if line.startswith("|")}


def test_report_metric_values_unchanged_by_interpretation_presence(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Cross-assertion: the four deterministic sections carry identical
    metric values whether or not the model successfully added a fifth."""
    monkeypatch.setenv("GMXA_RUN_ROOT", str(tmp_path / "runs_without"))
    monkeypatch.setattr("gmx_agent.llm.availability.is_llm_available", lambda _settings: False)
    result_without = runner.invoke(app, ["run", "rmsd", "--demo"])
    assert result_without.exit_code == 0
    report_without = (_single_run_directory(tmp_path / "runs_without") / "report.md").read_text()

    monkeypatch.setenv("GMXA_RUN_ROOT", str(tmp_path / "runs_with"))
    monkeypatch.setattr("gmx_agent.llm.availability.is_llm_available", lambda _settings: True)
    monkeypatch.setattr(
        "gmx_agent.llm.client.generate",
        lambda prompt, **_kwargs: "Narrative text.",
    )
    result_with = runner.invoke(app, ["run", "rmsd", "--demo"])
    assert result_with.exit_code == 0
    report_with = (_single_run_directory(tmp_path / "runs_with") / "report.md").read_text()

    assert _metrics_rows(report_without) == _metrics_rows(report_with)
    assert re.search(r"rmsd_mean.*0\.437884", report_without)
    assert re.search(r"rmsd_mean.*0\.437884", report_with)
