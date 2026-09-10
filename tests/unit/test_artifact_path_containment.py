"""`--resume` must not treat trace artifact paths outside run_dir as cache hits."""

from __future__ import annotations

import hashlib
from pathlib import Path

from gmx_agent.core.artifact import artifact_from_json
from gmx_agent.core.run_serialization import run_step_cache_policy
from gmx_agent.core.skill import SkillStatus
from gmx_agent.core.trace_schema import TraceRecord, TraceStep


def _trace_with_artifact_path(path: str, fingerprint: str) -> TraceRecord:
    artifact = artifact_from_json(
        {
            "kind": "timeseries",
            "path": path,
            "producer": "rmsd",
            "units": "nm",
            "meta": {},
            "fingerprint": fingerprint,
        }
    )
    return TraceRecord(
        trace_id="trace-containment",
        steps=[
            TraceStep(
                skill="rmsd",
                status=SkillStatus.OK.value,
                backend="mdanalysis",
                duration_s=0.1,
                cache_hit=False,
                warnings=[],
                artifacts=[artifact],
                fingerprint="step-fp",
            )
        ],
    )


def test_resume_cache_refuses_absolute_artifact_without_reading_it(tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    outside = tmp_path / "evil.bin"
    payload = b"outside-bytes"
    outside.write_bytes(payload)
    outside.chmod(0)
    fingerprint = hashlib.sha256(payload).hexdigest()
    policy = run_step_cache_policy(
        _trace_with_artifact_path(str(outside), fingerprint),
        run_dir=run_dir,
    )

    assert policy("rmsd", "step-fp", ()) is None


def test_resume_cache_refuses_parent_escape_without_reading_it(tmp_path: Path) -> None:
    run_dir = tmp_path / "nested" / "run"
    run_dir.mkdir(parents=True)
    outside = tmp_path / "outside.bin"
    payload = b"escaped-bytes"
    outside.write_bytes(payload)
    outside.chmod(0)
    fingerprint = hashlib.sha256(payload).hexdigest()
    policy = run_step_cache_policy(
        _trace_with_artifact_path("../../outside.bin", fingerprint),
        run_dir=run_dir,
    )

    assert policy("rmsd", "step-fp", ()) is None


def test_resume_cache_reuses_relative_artifact_inside_run_dir(tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    artifact_file = run_dir / "artifacts" / "rmsd.json"
    artifact_file.parent.mkdir(parents=True)
    payload = b"inside-bytes"
    artifact_file.write_bytes(payload)
    fingerprint = hashlib.sha256(payload).hexdigest()
    policy = run_step_cache_policy(
        _trace_with_artifact_path("artifacts/rmsd.json", fingerprint),
        run_dir=run_dir,
    )

    cached = policy("rmsd", "step-fp", ())

    assert cached is not None
    assert cached.result is not None
    assert cached.result.cache_hit is True
    assert cached.result.artifacts[0].path == Path("artifacts/rmsd.json")
