"""Run directory seam: creating the per-invocation directory and writing its
four metadata files. Public interface only -- assertions read the files back
off disk exactly as a later `--resume` or `diff` consumer would.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from gmx_agent.config.settings import Settings
from gmx_agent.core.artifact import Artifact, InputFile
from gmx_agent.core.errors import UserInputError
from gmx_agent.core.run_directory import (
    MANIFEST_FILENAME,
    TRACE_FILENAME,
    ReportInterpretation,
    TraceStep,
    create_run_directory,
    read_manifest,
    read_trace,
    write_manifest,
    write_plan,
    write_report,
    write_trace,
)


def test_create_run_directory_name_contains_timestamp_and_trace_id_short_code(
    tmp_path: Path,
) -> None:
    before = datetime.now(UTC)

    run_dir, created_at = create_run_directory(tmp_path, trace_id="0123456789ab")

    assert run_dir.exists()
    assert run_dir.parent == tmp_path
    assert run_dir.name.endswith("-01234567")
    # the timestamp component should be parseable and close to "now"
    timestamp_part = run_dir.name.rsplit("-", 1)[0]
    parsed = datetime.strptime(timestamp_part, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
    assert abs((parsed - before).total_seconds()) < 30
    # the returned created_at must agree with the directory's own timestamp,
    # not be recomputed later against a different clock read
    created_at_parsed = datetime.fromisoformat(created_at)
    assert created_at_parsed.strftime("%Y%m%dT%H%M%SZ") == timestamp_part


def test_create_run_directory_creates_missing_parents(tmp_path: Path) -> None:
    root = tmp_path / "nested" / "runs"

    run_dir, _created_at = create_run_directory(root, trace_id="abcdef123456")

    assert run_dir.is_dir()


def test_write_manifest_contains_trace_id_tool_version_config_and_inputs(
    tmp_path: Path,
) -> None:
    input_file = InputFile(path=tmp_path / "traj.dcd", size_bytes=42, mtime_ns=123)

    path = write_manifest(
        tmp_path,
        trace_id="abc123",
        tool_version="0.1.0",
        settings=Settings(),
        input_files=[input_file],
        created_at="2026-01-01T00:00:00+00:00",
    )

    data = json.loads(path.read_text())
    assert data["trace_id"] == "abc123"
    assert data["tool_version"] == "0.1.0"
    assert data["created_at"] == "2026-01-01T00:00:00+00:00"
    assert data["config"]["default_backend"] == "mdanalysis"
    assert data["inputs"] == [
        {"path": str(tmp_path / "traj.dcd"), "size_bytes": 42, "mtime_ns": 123}
    ]


def test_write_plan_contains_execution_graph(tmp_path: Path) -> None:
    from gmx_agent.core.run_directory import PlanStepRecord

    path = write_plan(
        tmp_path,
        trace_id="abc123",
        targets=["rmsf"],
        layers=[["pca"], ["rmsf"]],
        steps=[
            PlanStepRecord(
                skill="pca",
                requires=(),
                auto_added=True,
                layer=0,
            ),
            PlanStepRecord(
                skill="rmsf",
                requires=("pca",),
                auto_added=False,
                layer=1,
            ),
        ],
    )

    data = json.loads(path.read_text())
    assert data["trace_id"] == "abc123"
    assert data["targets"] == ["rmsf"]
    assert data["layers"] == [["pca"], ["rmsf"]]
    assert data["steps"][0]["skill"] == "pca"
    assert data["steps"][0]["auto_added"] is True
    assert data["steps"][1]["requires"] == ["pca"]


def test_write_plan_includes_generation_metadata_when_provided(tmp_path: Path) -> None:
    path = write_plan(
        tmp_path,
        trace_id="abc123",
        targets=[],
        layers=[],
        steps=[],
        generation={"mode": "natural_language", "degraded": True, "attempt_count": 4},
    )

    data = json.loads(path.read_text())
    assert data["generation"] == {
        "mode": "natural_language",
        "degraded": True,
        "attempt_count": 4,
    }


def test_write_manifest_leaves_no_leftover_tmp_file(tmp_path: Path) -> None:
    write_manifest(
        tmp_path,
        trace_id="abc123",
        tool_version="0.1.0",
        settings=Settings(),
        input_files=[],
        created_at="2026-01-01T00:00:00+00:00",
    )

    assert not (tmp_path / (MANIFEST_FILENAME + ".tmp")).exists()
    assert (tmp_path / MANIFEST_FILENAME).is_file()


def test_write_trace_records_step_fingerprint_and_resumed_from(tmp_path: Path) -> None:
    step = TraceStep(
        skill="rmsd",
        status="skipped",
        backend="mdanalysis",
        duration_s=0.0,
        cache_hit=True,
        warnings=[],
        artifacts=[],
        fingerprint="abc123",
    )

    path = write_trace(
        tmp_path,
        trace_id="new-trace",
        steps=[step],
        resumed_from="old-trace",
    )

    data = json.loads(path.read_text())
    assert data["trace_id"] == "new-trace"
    assert data["resumed_from"] == "old-trace"
    assert data["steps"][0]["fingerprint"] == "abc123"
    assert data["steps"][0]["status"] == "skipped"
    assert data["steps"][0]["cache_hit"] is True
    assert data["steps"][0]["duration_s"] == 0.0


def test_read_trace_round_trips_fingerprint_and_resumed_from(tmp_path: Path) -> None:
    artifact = Artifact(
        kind="timeseries",
        path=Path("artifacts/rmsd/rmsd_timeseries.json"),
        producer="rmsd",
        units="nm",
        meta={"n_frames": 98},
        fingerprint="deadbeef",
    )
    step = TraceStep(
        skill="rmsd",
        status="ok",
        backend="mdanalysis",
        duration_s=0.123,
        cache_hit=False,
        warnings=[],
        artifacts=[artifact],
        fingerprint="step-fp",
        metrics={"n_frames": {"value": 98.0, "unit": "", "kind": "count"}},
    )
    write_trace(tmp_path, trace_id="abc123", steps=[step], resumed_from=None)

    from gmx_agent.core.run_directory import read_trace

    record = read_trace(tmp_path)
    assert record.trace_id == "abc123"
    assert record.resumed_from is None
    assert record.steps[0].fingerprint == "step-fp"
    assert record.steps[0].metrics["n_frames"]["value"] == 98.0
    assert record.steps[0].artifacts[0].fingerprint == "deadbeef"


def test_trace_step_from_execution_records_worker_trace_id_for_log_join(
    tmp_path: Path,
) -> None:
    from gmx_agent.core.orchestrator import StepExecution
    from gmx_agent.core.run_serialization import trace_step_from_execution
    from gmx_agent.core.skill import SkillResult, SkillStatus

    execution = StepExecution(
        skill="rmsd",
        result=SkillResult(
            skill="rmsd",
            status=SkillStatus.OK,
            metrics={},
            backend_used="mdanalysis",
        ),
        error=None,
        duration_s=0.05,
        fingerprint="join-fp",
        input_files=(),
        worker_trace_id="trace-join-001",
        worker_pid=4242,
    )
    step = trace_step_from_execution(execution, backend_name="mdanalysis")
    assert step.worker_trace_id == "trace-join-001"

    write_trace(tmp_path, trace_id="trace-join-001", steps=[step])
    record = read_trace(tmp_path)
    assert record.steps[0].worker_trace_id == "trace-join-001"
    assert record.steps[0].worker_pid == 4242


def test_write_trace_contains_per_step_timing_backend_and_artifacts(tmp_path: Path) -> None:
    artifact = Artifact(
        kind="timeseries",
        path=Path("artifacts/rmsd/rmsd_timeseries.json"),
        producer="rmsd",
        units="nm",
        meta={"n_frames": 98},
        fingerprint="deadbeef",
    )
    step = TraceStep(
        skill="rmsd",
        status="ok",
        backend="mdanalysis",
        duration_s=0.123,
        cache_hit=False,
        warnings=[],
        artifacts=[artifact],
    )

    path = write_trace(tmp_path, trace_id="abc123", steps=[step])

    data = json.loads(path.read_text())
    assert data["trace_id"] == "abc123"
    assert data["steps"][0]["skill"] == "rmsd"
    assert data["steps"][0]["status"] == "ok"
    assert data["steps"][0]["backend"] == "mdanalysis"
    assert data["steps"][0]["duration_s"] == pytest.approx(0.123)
    assert data["steps"][0]["cache_hit"] is False
    assert data["steps"][0]["warnings"] == []
    assert data["steps"][0]["artifacts"] == [
        {
            "kind": "timeseries",
            "path": "artifacts/rmsd/rmsd_timeseries.json",
            "producer": "rmsd",
            "units": "nm",
            "meta": {"n_frames": 98},
            "fingerprint": "deadbeef",
        }
    ]
    assert data["steps"][0]["error"] is None


def test_write_trace_records_a_failed_step_with_its_error(tmp_path: Path) -> None:
    step = TraceStep(
        skill="rmsd",
        status="failed",
        backend="mdanalysis",
        duration_s=0.01,
        cache_hit=False,
        warnings=[],
        artifacts=[],
        error={"type": "UserInputError", "message": "--topology file not found: x.psf"},
    )

    path = write_trace(tmp_path, trace_id="abc123", steps=[step])

    data = json.loads(path.read_text())
    assert data["steps"][0]["status"] == "failed"
    assert data["steps"][0]["artifacts"] == []
    assert data["steps"][0]["error"] == {
        "type": "UserInputError",
        "message": "--topology file not found: x.psf",
    }


def _sample_step(
    *,
    skill: str = "rmsd",
    metrics: dict[str, dict[str, object]] | None = None,
    warnings: list[str] | None = None,
    artifacts: list[Artifact] | None = None,
    cache_hit: bool = False,
    duration_s: float = 0.123,
) -> TraceStep:
    return TraceStep(
        skill=skill,
        status="ok",
        backend="mdanalysis",
        duration_s=duration_s,
        cache_hit=cache_hit,
        warnings=warnings or [],
        artifacts=artifacts or [],
        fingerprint="fp",
        metrics=metrics,
    )


def test_run_metadata_text_io_passes_utf8_encoding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original_write = Path.write_text
    original_read = Path.read_text

    def write_text(
        self: Path,
        data: str,
        encoding: str | None = None,
        errors: str | None = None,
        newline: str | None = None,
    ) -> int:
        if encoding is None:
            raise TypeError("encoding is required")
        return original_write(self, data, encoding=encoding, errors=errors, newline=newline)

    def read_text(self: Path, encoding: str | None = None, errors: str | None = None) -> str:
        if encoding is None:
            raise TypeError("encoding is required")
        return original_read(self, encoding=encoding, errors=errors)

    monkeypatch.setattr(Path, "write_text", write_text)
    monkeypatch.setattr(Path, "read_text", read_text)

    write_trace(tmp_path, trace_id="enc", steps=[_sample_step()], resumed_from=None)
    record = read_trace(tmp_path)
    assert record.trace_id == "enc"
    manifest = write_manifest(
        tmp_path,
        trace_id="enc",
        tool_version="0.1.0",
        settings=Settings(),
        input_files=[],
        created_at="2026-01-01T00:00:00+00:00",
    )
    assert read_manifest(manifest.parent).trace_id == "enc"


def test_read_trace_on_truncated_json_raises_user_input_error(tmp_path: Path) -> None:
    (tmp_path / TRACE_FILENAME).write_text('{"trace_id": "abc", "steps": [')

    with pytest.raises(UserInputError, match=TRACE_FILENAME):
        read_trace(tmp_path)


def test_read_trace_on_missing_required_key_raises_user_input_error(tmp_path: Path) -> None:
    (tmp_path / TRACE_FILENAME).write_text(json.dumps({"steps": []}))

    with pytest.raises(UserInputError, match="not complete enough"):
        read_trace(tmp_path)


def test_read_manifest_on_truncated_json_raises_user_input_error(tmp_path: Path) -> None:
    (tmp_path / MANIFEST_FILENAME).write_text('{"trace_id": "abc"')

    with pytest.raises(UserInputError, match=MANIFEST_FILENAME):
        read_manifest(tmp_path)


def test_write_report_returns_markdown_named_report(tmp_path: Path) -> None:
    path = write_report(tmp_path, trace_id="abc123", steps=[_sample_step()])

    assert path.name == "report.md"
    assert path.read_text()


def test_write_report_metrics_table_contains_skill_metric_value_and_unit(
    tmp_path: Path,
) -> None:
    step = _sample_step(metrics={"rmsd_mean": {"value": 0.437884, "unit": "nm", "kind": "float"}})

    path = write_report(tmp_path, trace_id="abc123", steps=[step])

    content = path.read_text()
    assert "rmsd" in content
    assert "rmsd_mean" in content
    assert "0.437884" in content
    assert "nm" in content


def test_write_report_renders_count_boolean_and_text_metric_kinds(tmp_path: Path) -> None:
    step = _sample_step(
        metrics={
            "n_frames": {"value": 98.0, "unit": "", "kind": "count"},
            "converged": {"value": 0.0, "unit": "", "kind": "boolean"},
            "flexible_regions": {"value": "33-59, 124-133", "unit": "", "kind": "text"},
        }
    )

    path = write_report(tmp_path, trace_id="abc123", steps=[step])

    content = path.read_text()
    assert "98" in content
    assert "no" in content
    assert "33-59, 124-133" in content


def test_write_report_inlines_plot_artifacts_with_relative_paths(tmp_path: Path) -> None:
    plot = Artifact(
        kind="plot",
        path=Path("artifacts/rmsd/rmsd_plot.png"),
        producer="rmsd",
        units=None,
        meta={},
        fingerprint="deadbeef",
    )
    table = Artifact(
        kind="table",
        path=Path("artifacts/rmsd/rmsd_table.csv"),
        producer="rmsd",
        units=None,
        meta={},
        fingerprint="beadfeed",
    )
    step = _sample_step(artifacts=[plot, table])

    path = write_report(tmp_path, trace_id="abc123", steps=[step])

    content = path.read_text()
    assert "artifacts/rmsd/rmsd_plot.png" in content
    assert not content.startswith("/")
    # non-plot artifacts (tables) are not inlined as images
    assert "rmsd_table.csv" not in content


def test_write_report_contains_execution_metadata_per_step(tmp_path: Path) -> None:
    step = _sample_step(skill="rmsd", cache_hit=True, duration_s=0.456)

    path = write_report(tmp_path, trace_id="trace-xyz", steps=[step])

    content = path.read_text()
    assert "trace-xyz" in content
    assert "mdanalysis" in content
    assert "0.456" in content
    assert "yes" in content  # cache hit rendered truthfully


def test_write_report_lists_resumed_from_when_present(tmp_path: Path) -> None:
    path = write_report(
        tmp_path, trace_id="new-trace", steps=[_sample_step()], resumed_from="old-trace"
    )

    assert "old-trace" in path.read_text()


def test_write_report_aggregates_warnings_across_all_steps(tmp_path: Path) -> None:
    steps = [
        _sample_step(skill="rmsd", warnings=["PBC artifact detected, run gmx trjconv"]),
        _sample_step(skill="rmsf", warnings=["frame-level parallel not supported, ran serial"]),
    ]

    path = write_report(tmp_path, trace_id="abc123", steps=steps)

    content = path.read_text()
    assert "PBC artifact detected, run gmx trjconv" in content
    assert "frame-level parallel not supported, ran serial" in content


def test_write_report_notes_absence_of_warnings_and_metrics(tmp_path: Path) -> None:
    path = write_report(tmp_path, trace_id="abc123", steps=[_sample_step(metrics={})])

    content = path.read_text()
    assert "No warnings" in content


def test_write_report_without_interpretation_has_no_ai_generated_section_or_markers(
    tmp_path: Path,
) -> None:
    """FR-RPT-4: no reasoning service -> report unchanged, no empty marker block."""
    path = write_report(tmp_path, trace_id="abc123", steps=[_sample_step()])

    content = path.read_text()
    assert "## Interpretation" not in content
    assert "AI-GENERATED" not in content


def test_write_report_with_interpretation_text_adds_marked_section(tmp_path: Path) -> None:
    interpretation = ReportInterpretation(
        text="RMSD converges after 20 ns; the system is broadly stable."
    )

    path = write_report(
        tmp_path, trace_id="abc123", steps=[_sample_step()], interpretation=interpretation
    )

    content = path.read_text()
    assert "## Interpretation" in content
    assert "<!-- AI-GENERATED -->" in content
    assert "<!-- /AI-GENERATED -->" in content
    assert "RMSD converges after 20 ns; the system is broadly stable." in content
    # the marked block must sit between the begin/end sentinels
    begin = content.index("<!-- AI-GENERATED -->")
    end = content.index("<!-- /AI-GENERATED -->")
    body = content.index("RMSD converges after 20 ns")
    assert begin < body < end
    # not a "scientific conclusion" -- readers must see the disclaimer inline
    assert "not a scientific conclusion" in content.lower()


def test_write_report_with_interpretation_failure_warning_has_no_interpretation_section(
    tmp_path: Path,
) -> None:
    """Model call failed/timed out: report still generated, no section, one warning."""
    interpretation = ReportInterpretation(warning="AI interpretation unavailable: timed out")

    path = write_report(
        tmp_path, trace_id="abc123", steps=[_sample_step()], interpretation=interpretation
    )

    content = path.read_text()
    assert "## Interpretation" not in content
    assert "AI-GENERATED" not in content
    assert "AI interpretation unavailable: timed out" in content


def test_write_report_interpretation_does_not_change_other_sections(tmp_path: Path) -> None:
    """Cross-assertion: Metrics/Plots/Execution metadata are byte-identical
    whether or not an interpretation is attached."""
    plot = Artifact(
        kind="plot",
        path=Path("artifacts/rmsd/rmsd_plot.png"),
        producer="rmsd",
        units=None,
        meta={},
        fingerprint="deadbeef",
    )
    step = _sample_step(
        metrics={"rmsd_mean": {"value": 0.437884, "unit": "nm", "kind": "float"}},
        artifacts=[plot],
    )

    def _section(content: str, heading: str, next_heading: str) -> str:
        start = content.index(heading)
        end = content.index(next_heading)
        return content[start:end]

    without_dir = tmp_path / "without"
    with_dir = tmp_path / "with"
    without_dir.mkdir()
    with_dir.mkdir()

    without = write_report(without_dir, trace_id="abc123", steps=[step]).read_text()
    with_interp = write_report(
        with_dir,
        trace_id="abc123",
        steps=[step],
        interpretation=ReportInterpretation(text="Narrative text."),
    ).read_text()

    for heading, next_heading in (
        ("## Metrics", "## Plots"),
        ("## Plots", "## Execution metadata"),
        ("## Execution metadata", "## Warnings"),
    ):
        assert _section(without, heading, next_heading) == _section(
            with_interp, heading, next_heading
        )
