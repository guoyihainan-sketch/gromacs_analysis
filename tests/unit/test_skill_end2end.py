"""Skill.run() contract seam for end2end: per-frame distance between the
first and last atom in the selection.

The demo trajectory is MDAnalysis's own bundled AdK dataset (PSF/DCD, from
the MDAnalysisTests package): 214 alpha carbons under the default selection
is a documented fact about that fixture, not something this code computes.

`distance_mean`/`distance_max`/`distance_min` are checked against literals
obtained by running MDAnalysis directly in an independent script (not by
re-deriving the numbers from this codebase).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend
from gmx_agent.config.settings import Settings
from gmx_agent.core.artifact import ArtifactStore
from gmx_agent.core.errors import UserInputError
from gmx_agent.core.fingerprint import compute_step_fingerprint
from gmx_agent.core.skill import SkillContext, SkillStatus
from gmx_agent.skills.end2end import End2EndParams, End2EndSkill

pytest.importorskip("MDAnalysisTests")


@pytest.fixture
def ctx(tmp_path: Path) -> SkillContext:
    return SkillContext(
        backend=MDAnalysisBackend(),
        settings=Settings(),
        trace_id="test-trace",
        run_dir=tmp_path,
        artifacts=ArtifactStore(),
    )


def test_demo_run_reports_correct_units_and_hand_checked_values(ctx: SkillContext) -> None:
    result = End2EndSkill().run(ctx, End2EndParams(demo=True))

    assert result.skill == "end2end"
    assert result.status == SkillStatus.OK
    assert result.backend_used == "mdanalysis"
    assert result.cache_hit is False
    assert result.duration_s > 0

    assert result.units["distance_mean"] == "nm"
    assert result.units["distance_max"] == "nm"
    assert result.units["distance_min"] == "nm"

    assert result.metrics["n_frames"].value == 98
    assert result.metrics["n_frames"].render() == "98"

    assert result.metrics["distance_mean"].value == pytest.approx(0.979602, abs=1e-4)
    assert result.metrics["distance_max"].value == pytest.approx(1.133106, abs=1e-4)
    assert result.metrics["distance_min"].value == pytest.approx(0.838506, abs=1e-4)


def test_demo_run_produces_three_artifacts_written_under_run_dir(ctx: SkillContext) -> None:
    result = End2EndSkill().run(ctx, End2EndParams(demo=True))

    assert len(result.artifacts) == 3
    kinds = {artifact.kind for artifact in result.artifacts}
    assert kinds == {"timeseries", "table", "plot"}
    timeseries = next(a for a in result.artifacts if a.kind == "timeseries")
    assert timeseries.producer == "end2end"
    assert timeseries.units == "nm"
    assert (ctx.run_dir / timeseries.path).exists()
    assert ctx.artifacts.get("timeseries") is timeseries


def test_demo_run_reports_input_files_with_absolute_paths(ctx: SkillContext) -> None:
    result = End2EndSkill().run(ctx, End2EndParams(demo=True))

    assert len(result.input_files) == 2
    for input_file in result.input_files:
        assert input_file.path.is_absolute()
        assert input_file.size_bytes > 0


def test_missing_trajectory_path_raises_actionable_user_input_error(
    ctx: SkillContext, tmp_path: Path
) -> None:
    missing = tmp_path / "does-not-exist.xtc"
    params = End2EndParams(trajectory=missing, topology=missing)

    with pytest.raises(UserInputError, match="not found"):
        End2EndSkill().run(ctx, params)


def test_demo_without_trajectory_or_topology_and_without_demo_flag_is_user_error(
    ctx: SkillContext,
) -> None:
    with pytest.raises(UserInputError):
        End2EndSkill().run(ctx, End2EndParams())


def test_describe_inputs_differs_between_demo_and_distinct_real_files(
    ctx: SkillContext, tmp_path: Path
) -> None:
    demo_inputs = End2EndSkill().describe_inputs(End2EndParams(demo=True))

    trajectory = tmp_path / "traj.dcd"
    topology = tmp_path / "topo.psf"
    trajectory.write_bytes(b"trajectory-bytes")
    topology.write_bytes(b"topology-bytes")
    real_inputs = End2EndSkill().describe_inputs(
        End2EndParams(trajectory=trajectory, topology=topology)
    )

    assert demo_inputs != real_inputs
    assert {f.path for f in real_inputs} == {trajectory.resolve(), topology.resolve()}


def test_fingerprint_changes_when_end2end_trajectory_file_changes(tmp_path: Path) -> None:
    topology = tmp_path / "topo.psf"
    topology.write_bytes(b"topology-bytes")
    trajectory_a = tmp_path / "traj_a.dcd"
    trajectory_a.write_bytes(b"aaa")
    trajectory_b = tmp_path / "traj_b.dcd"
    trajectory_b.write_bytes(b"bbb")

    params_a = End2EndParams(trajectory=trajectory_a, topology=topology)
    params_b = End2EndParams(trajectory=trajectory_b, topology=topology)

    fingerprint_a = compute_step_fingerprint(
        input_files=End2EndSkill().describe_inputs(params_a),
        params=params_a,
        skill_version=End2EndSkill.version,
        backend_name="mdanalysis",
    )
    fingerprint_b = compute_step_fingerprint(
        input_files=End2EndSkill().describe_inputs(params_b),
        params=params_b,
        skill_version=End2EndSkill.version,
        backend_name="mdanalysis",
    )

    assert fingerprint_a != fingerprint_b
