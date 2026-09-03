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
from gmx_agent.core.run_directory import (
    TraceStep,
    create_run_directory,
    write_manifest,
    write_plan,
    write_report_placeholder,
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


def test_write_report_placeholder_is_markdown_containing_trace_id(tmp_path: Path) -> None:
    path = write_report_placeholder(tmp_path, trace_id="abc123")

    content = path.read_text()
    assert "abc123" in content
    assert path.name == "report.md"
