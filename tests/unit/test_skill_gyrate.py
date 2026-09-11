"""Skill.run() contract seam for gyrate."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend
from gmx_agent.config.settings import Settings
from gmx_agent.core.artifact import ArtifactStore
from gmx_agent.core.errors import UserInputError
from gmx_agent.core.fingerprint import compute_step_fingerprint
from gmx_agent.core.skill import SkillContext, SkillStatus
from gmx_agent.skills.gyrate.skill import GyrateParams, GyrateSkill


@pytest.fixture
def ctx(tmp_path: Path) -> SkillContext:
    return SkillContext(
        backend=MDAnalysisBackend(),
        settings=Settings(),
        trace_id="test-trace",
        run_dir=tmp_path,
        artifacts=ArtifactStore(),
    )


def test_demo_run_reports_gyrate_statistics_and_axis_components(ctx: SkillContext) -> None:
    result = GyrateSkill().run(ctx, GyrateParams(demo=True))

    assert result.skill == "gyrate"
    assert result.status == SkillStatus.OK
    assert result.backend_used == "mdanalysis"
    assert result.duration_s > 0

    assert result.units["gyrate_mean"] == "nm"
    assert result.units["axis1_mean"] == "nm"
    assert result.units["axis2_mean"] == "nm"
    assert result.units["axis3_mean"] == "nm"

    assert result.metrics["n_frames"].value == 98

    # One AdK golden; remaining gyrate numbers are physical invariants.
    assert result.metrics["gyrate_mean"].value == pytest.approx(1.812329, abs=1e-4)
    assert result.metrics["gyrate_mean"].value > 0
    assert (
        result.metrics["gyrate_min"].value
        <= result.metrics["gyrate_mean"].value
        <= result.metrics["gyrate_max"].value
    )
    assert result.metrics["gyrate_std"].value >= 0
    assert result.metrics["axis1_mean"].value > 0
    assert result.metrics["axis2_mean"].value > 0
    assert result.metrics["axis3_mean"].value > 0


def test_rigid_rotation_has_constant_radius_of_gyration(
    ctx: SkillContext, rigid_rotation_system: Callable[..., tuple[Path, Path]]
) -> None:
    """A rigid body only rotates, so Rg cannot change from frame to frame."""
    topology, trajectory = rigid_rotation_system()
    result = GyrateSkill().run(
        ctx,
        GyrateParams(topology=topology, trajectory=trajectory),
    )
    assert result.metrics["gyrate_mean"].value > 0
    assert result.metrics["gyrate_std"].value == pytest.approx(0.0, abs=1e-3)


def test_demo_run_produces_timeseries_artifact(ctx: SkillContext) -> None:
    result = GyrateSkill().run(ctx, GyrateParams(demo=True))

    assert len(result.artifacts) == 3
    kinds = {artifact.kind for artifact in result.artifacts}
    assert kinds == {"timeseries", "table", "plot"}
    artifact = next(a for a in result.artifacts if a.kind == "timeseries")
    assert artifact.kind == "timeseries"
    assert artifact.producer == "gyrate"
    assert artifact.units == "nm"
    assert (ctx.run_dir / artifact.path).exists()

    assert ctx.artifacts.get("timeseries", producer="gyrate") is artifact


def test_demo_run_reports_input_files_with_absolute_paths(ctx: SkillContext) -> None:
    result = GyrateSkill().run(ctx, GyrateParams(demo=True))

    assert len(result.input_files) == 2
    for input_file in result.input_files:
        assert input_file.path.is_absolute()
        assert input_file.size_bytes > 0


def test_missing_trajectory_path_raises_actionable_user_input_error(
    ctx: SkillContext, tmp_path: Path
) -> None:
    missing = tmp_path / "does-not-exist.xtc"
    params = GyrateParams(trajectory=missing, topology=missing)

    with pytest.raises(UserInputError, match="not found"):
        GyrateSkill().run(ctx, params)


def test_describe_inputs_differs_between_demo_and_distinct_real_files(
    tmp_path: Path,
) -> None:
    demo_inputs = GyrateSkill().describe_inputs(GyrateParams(demo=True))

    trajectory = tmp_path / "traj.dcd"
    topology = tmp_path / "topo.psf"
    trajectory.write_bytes(b"trajectory-bytes")
    topology.write_bytes(b"topology-bytes")
    real_inputs = GyrateSkill().describe_inputs(
        GyrateParams(trajectory=trajectory, topology=topology)
    )

    assert demo_inputs != real_inputs
    assert {f.path for f in real_inputs} == {trajectory.resolve(), topology.resolve()}


def test_fingerprint_changes_when_gyrate_trajectory_file_changes(tmp_path: Path) -> None:
    topology = tmp_path / "topo.psf"
    topology.write_bytes(b"topology-bytes")
    trajectory_a = tmp_path / "traj_a.dcd"
    trajectory_a.write_bytes(b"aaa")
    trajectory_b = tmp_path / "traj_b.dcd"
    trajectory_b.write_bytes(b"bbb")

    params_a = GyrateParams(trajectory=trajectory_a, topology=topology)
    params_b = GyrateParams(trajectory=trajectory_b, topology=topology)

    fingerprint_a = compute_step_fingerprint(
        input_files=GyrateSkill().describe_inputs(params_a),
        params=params_a,
        skill_version=GyrateSkill.version,
        backend_name="mdanalysis",
    )
    fingerprint_b = compute_step_fingerprint(
        input_files=GyrateSkill().describe_inputs(params_b),
        params=params_b,
        skill_version=GyrateSkill.version,
        backend_name="mdanalysis",
    )

    assert fingerprint_a != fingerprint_b
