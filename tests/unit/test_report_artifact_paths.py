"""`report.md` must not echo artifact paths that leave the run directory."""

from __future__ import annotations

from pathlib import Path

from gmx_agent.core.artifact import Artifact
from gmx_agent.core.report import write_report
from gmx_agent.core.trace_schema import TraceStep


def _plot_step(path: Path) -> TraceStep:
    return TraceStep(
        skill="rmsd",
        status="ok",
        backend="mdanalysis",
        duration_s=0.1,
        cache_hit=False,
        warnings=[],
        artifacts=[
            Artifact(
                kind="plot",
                path=path,
                producer="rmsd",
                units=None,
                meta={},
                fingerprint="deadbeef",
            )
        ],
        fingerprint="fp",
    )


def test_write_report_omits_absolute_plot_path_outside_run_dir(tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    leaked = tmp_path / "gmxa-outside" / "rmsd_plot.png"

    content = write_report(run_dir, trace_id="abc123", steps=[_plot_step(leaked)]).read_text(
        encoding="utf-8"
    )

    assert leaked.as_posix() not in content
    assert "outside run_dir, omitted" in content


def test_write_report_omits_parent_escape_plot_path(tmp_path: Path) -> None:
    leaked = Path("../../outside/rmsd_plot.png")

    content = write_report(tmp_path, trace_id="abc123", steps=[_plot_step(leaked)]).read_text(
        encoding="utf-8"
    )

    assert leaked.as_posix() not in content
    assert "outside run_dir, omitted" in content
