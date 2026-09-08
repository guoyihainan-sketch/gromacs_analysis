"""Summary report seam (ticket 19): `report.md` after `gmxa run` -- metrics
table, inlined plots, execution metadata, and warnings, all deterministic
(no LLM call) and cross-checked against `trace.json`/`SkillResult` values.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import numpy as np
import pytest
from typer.testing import CliRunner

from gmx_agent.cli.main import app

pytest.importorskip("MDAnalysisTests")

runner = CliRunner()


@pytest.fixture(autouse=True)
def _run_root_under_tmp_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GMXA_RUN_ROOT", str(tmp_path / "runs"))


def _single_run_directory(run_root: Path) -> Path:
    children = [path for path in run_root.iterdir() if path.is_dir()]
    assert len(children) == 1
    return children[0]


def test_report_metrics_match_trace_json_values_exactly(tmp_path: Path) -> None:
    result = runner.invoke(app, ["run", "rmsd", "--demo"])
    assert result.exit_code == 0

    run_dir = _single_run_directory(tmp_path / "runs")
    trace = json.loads((run_dir / "trace.json").read_text())
    report = (run_dir / "report.md").read_text()

    metrics = trace["steps"][0]["metrics"]
    assert metrics  # sanity: rmsd always reports metrics
    for name, item in metrics.items():
        assert name in report
        if item["kind"] == "float":
            assert f"{float(item['value']):.6f}" in report
        elif item["kind"] == "count":
            assert str(int(float(item["value"]))) in report


def test_report_inlines_every_plot_artifact_produced(tmp_path: Path) -> None:
    result = runner.invoke(app, ["run", "rmsd", "--demo"])
    assert result.exit_code == 0

    run_dir = _single_run_directory(tmp_path / "runs")
    trace = json.loads((run_dir / "trace.json").read_text())
    report = (run_dir / "report.md").read_text()

    plot_artifacts = [a for a in trace["steps"][0]["artifacts"] if a["kind"] == "plot"]
    assert plot_artifacts
    for artifact in plot_artifacts:
        assert artifact["path"] in report
        assert not artifact["path"].startswith("/")


def test_report_survives_moving_the_whole_run_directory(tmp_path: Path) -> None:
    result = runner.invoke(app, ["run", "rmsd", "--demo"])
    assert result.exit_code == 0

    run_dir = _single_run_directory(tmp_path / "runs")
    moved_dir = tmp_path / "moved-elsewhere"
    shutil.move(str(run_dir), str(moved_dir))

    report = (moved_dir / "report.md").read_text()
    trace = json.loads((moved_dir / "trace.json").read_text())
    plot_path = next(a["path"] for a in trace["steps"][0]["artifacts"] if a["kind"] == "plot")

    assert plot_path in report
    # the relative path in the report resolves against the run directory's
    # *new* location without any edits, because it never held an absolute one
    assert (moved_dir / plot_path).is_file()


def test_report_contains_trace_id_and_per_step_backend_and_duration(tmp_path: Path) -> None:
    result = runner.invoke(app, ["run", "rmsd", "rmsf", "--demo"])
    assert result.exit_code == 0

    run_dir = _single_run_directory(tmp_path / "runs")
    trace = json.loads((run_dir / "trace.json").read_text())
    report = (run_dir / "report.md").read_text()

    assert trace["trace_id"] in report
    for step in trace["steps"]:
        assert step["backend"] in report
        assert f"{step['duration_s']:.6f}" in report


def test_report_aggregates_pbc_warning_from_step_warnings(tmp_path: Path) -> None:
    import MDAnalysis as mda  # noqa: N813
    from MDAnalysis.coordinates.DCD import DCDWriter
    from MDAnalysis.coordinates.memory import MemoryReader

    topology = tmp_path / "jump.pdb"
    trajectory = tmp_path / "jump.dcd"
    frame_zero = np.array(
        [[1.0, 1.0, 1.0], [2.0, 1.0, 1.0], [1.0, 2.0, 1.0], [1.0, 1.0, 2.0]],
        dtype=np.float32,
    )
    frame_one = frame_zero + np.array([30.0, 0.0, 0.0], dtype=np.float32)
    universe = mda.Universe.empty(n_atoms=4, n_residues=1, atom_resindex=[0, 0, 0, 0])
    universe.add_TopologyAttr("name", ["CA1", "CA2", "CA3", "CA4"])
    universe.load_new(np.stack([frame_zero, frame_one]), format=MemoryReader)
    universe.atoms.write(topology)
    with DCDWriter(str(trajectory), universe.atoms.n_atoms) as writer:
        for _ts in universe.trajectory:
            universe.trajectory.ts.dimensions = [50.0, 50.0, 50.0, 90.0, 90.0, 90.0]
            writer.write(universe)

    result = runner.invoke(
        app,
        [
            "run",
            "rmsd",
            "--topology",
            str(topology),
            "--trajectory",
            str(trajectory),
            "--selection",
            "all",
        ],
    )
    assert result.exit_code == 0

    run_dir = _single_run_directory(tmp_path / "runs")
    report = (run_dir / "report.md").read_text()
    assert "gmx trjconv" in report


def test_report_metrics_and_plots_sections_never_call_the_llm(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """`core/run_directory.py::write_report` itself makes no LLM call (ticket
    19's guarantee): the four deterministic sections are formatted purely
    from `TraceStep`/`Artifact` records already on disk. Ticket 26 adds an
    *optional fifth* section, generated by `core.run_directory.build_report_interpretation`
    before `write_report` is called -- so the full `gmxa run` pipeline does
    probe LLM availability now (asserted below), but the report's core four
    sections and their values are unaffected either way (see
    `test_report_interpretation.py` for that cross-assertion in detail).
    """
    availability_calls: list[object] = []
    monkeypatch.setattr(
        "gmx_agent.llm.availability.is_llm_available",
        lambda settings: availability_calls.append(settings) or False,
    )

    result = runner.invoke(app, ["run", "rmsd", "--demo"])
    assert result.exit_code == 0

    run_dir = _single_run_directory(tmp_path / "runs")
    report = (run_dir / "report.md").read_text()
    assert report
    assert availability_calls  # ticket 26: the pipeline does check availability now
    assert "## Interpretation" not in report  # unavailable -> no section added


def test_report_generated_for_plan_command_path(tmp_path: Path) -> None:
    plan_file = tmp_path / "plan.yaml"
    plan_file.write_text(
        "thought: quick check\n"
        "trajectory: demo\n"
        "topology: demo\n"
        "steps:\n"
        "  - skill: rmsd\n"
        "    params:\n"
        "      demo: true\n"
        "    rationale: sanity check\n"
    )

    result = runner.invoke(app, ["plan", "--from-file", str(plan_file)])
    assert result.exit_code == 0, result.output

    run_dir = _single_run_directory(tmp_path / "runs")
    report = (run_dir / "report.md").read_text()
    assert "rmsd_mean" in report
