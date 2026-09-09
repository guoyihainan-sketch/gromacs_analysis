"""Run lifecycle seam: exception-path metadata must keep parsed inputs."""

from __future__ import annotations

import json
from pathlib import Path

from gmx_agent.backends.registry import resolve_backend
from gmx_agent.config.settings import Settings
from gmx_agent.core.artifact import InputFile
from gmx_agent.core.dag import ExecutionPlan, PlanStep
from gmx_agent.core.errors import BackendError
from gmx_agent.core.run_directory import MANIFEST_FILENAME
from gmx_agent.core.run_lifecycle import StartedRun, persist_exception_failure


def test_persist_exception_failure_records_parsed_input_files(tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    trajectory = tmp_path / "traj.dcd"
    input_file = InputFile(path=trajectory, size_bytes=42, mtime_ns=123)
    started = StartedRun(
        run_dir=run_dir,
        created_at="2026-01-01T00:00:00+00:00",
        backend=resolve_backend("mdanalysis"),
        backend_warnings=(),
        resumed_from=None,
        plan=ExecutionPlan(
            targets=("rmsd",),
            layers=(("rmsd",),),
            steps=(PlanStep(skill="rmsd", requires=(), auto_added=False),),
        ),
    )

    persist_exception_failure(
        started,
        trace_id="exc-trace",
        settings=Settings(),
        skill_name="rmsd",
        duration_s=0.1,
        error=BackendError("boom"),
        input_files=[input_file],
    )

    data = json.loads((run_dir / MANIFEST_FILENAME).read_text(encoding="utf-8"))
    assert data["inputs"] == [
        {"path": str(trajectory), "size_bytes": 42, "mtime_ns": 123},
    ]
