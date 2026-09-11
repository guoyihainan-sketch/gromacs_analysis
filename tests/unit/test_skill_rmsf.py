"""Skill.run() contract seam for rmsf: call run() with a constructed
context and params, assert on the returned SkillResult. Public interface
only -- mirrors tests/unit/test_skill_rmsd.py's structure.

The demo trajectory is MDAnalysis's own bundled AdK dataset (PSF/DCD, from
the MDAnalysisTests package): 214 residues under the default `protein and
name CA` selection is a documented fact about that fixture, not something
this code computes.

`rmsf_mean` is checked against a literal obtained by running MDAnalysis's
own `analysis.rms.RMSF` directly in an independent script (not by
re-deriving the number from this codebase). Other AdK RMSF statistics
are physical invariants (non-negative, ordered).
"""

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
from gmx_agent.skills.rmsf.skill import RmsfParams, RmsfSkill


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
    result = RmsfSkill().run(ctx, RmsfParams(demo=True))

    assert result.skill == "rmsf"
    assert result.status == SkillStatus.OK
    assert result.backend_used == "mdanalysis"
    assert result.cache_hit is False
    assert result.duration_s > 0

    assert result.units["rmsf_mean"] == "nm"
    assert result.units["rmsf_max"] == "nm"
    assert result.units["rmsf_min"] == "nm"
    assert result.units["rmsf_std"] == "nm"

    # independent literal: fixed size of the fixture under the default selection
    assert result.metrics["n_residues"].value == 214
    assert result.metrics["n_residues"].render() == "214"

    # One AdK golden; remaining RMSF numbers are non-negativity / ordering.
    assert result.metrics["rmsf_mean"].value == pytest.approx(0.190457, abs=1e-4)
    assert result.metrics["rmsf_min"].value >= 0
    assert result.metrics["rmsf_mean"].value >= 0
    assert result.metrics["rmsf_max"].value >= 0
    assert (
        result.metrics["rmsf_min"].value
        <= result.metrics["rmsf_mean"].value
        <= result.metrics["rmsf_max"].value
    )
    assert result.metrics["rmsf_std"].value >= 0

    assert result.metrics["n_flexible_regions"].value == 3
    assert result.metrics["flexible_regions"].render() == "33-58, 124-133, 140-158"


def test_rigid_rotation_has_near_zero_rmsf(
    ctx: SkillContext, rigid_rotation_system: Callable[..., tuple[Path, Path]]
) -> None:
    """A rigid body has no per-residue fluctuation about the fitted structure."""
    topology, trajectory = rigid_rotation_system()
    result = RmsfSkill().run(
        ctx,
        RmsfParams(topology=topology, trajectory=trajectory),
    )
    assert result.metrics["rmsf_min"].value >= 0
    assert result.metrics["rmsf_max"].value == pytest.approx(0.0, abs=1e-3)


def test_demo_run_produces_one_per_residue_artifact_written_under_run_dir(
    ctx: SkillContext,
) -> None:
    result = RmsfSkill().run(ctx, RmsfParams(demo=True))

    assert len(result.artifacts) == 3
    kinds = {artifact.kind for artifact in result.artifacts}
    assert kinds == {"per_residue", "table", "plot"}
    artifact = next(a for a in result.artifacts if a.kind == "per_residue")
    assert artifact.kind == "per_residue"
    assert artifact.producer == "rmsf"
    assert artifact.units == "nm"
    assert (ctx.run_dir / artifact.path).exists()

    assert ctx.artifacts.get("per_residue") is artifact


def test_demo_run_reports_input_files_with_absolute_paths(ctx: SkillContext) -> None:
    result = RmsfSkill().run(ctx, RmsfParams(demo=True))

    assert len(result.input_files) == 2
    for input_file in result.input_files:
        assert input_file.path.is_absolute()
        assert input_file.size_bytes > 0


def test_missing_trajectory_path_raises_actionable_user_input_error(
    ctx: SkillContext, tmp_path: Path
) -> None:
    missing = tmp_path / "does-not-exist.xtc"
    params = RmsfParams(trajectory=missing, topology=missing)

    with pytest.raises(UserInputError, match="not found"):
        RmsfSkill().run(ctx, params)


def test_demo_without_trajectory_or_topology_and_without_demo_flag_is_user_error(
    ctx: SkillContext,
) -> None:
    with pytest.raises(UserInputError):
        RmsfSkill().run(ctx, RmsfParams())


def test_describe_inputs_differs_between_demo_and_distinct_real_files(
    ctx: SkillContext, tmp_path: Path
) -> None:
    # Regression for the 06/05 merge conflict: RmsfSkill inherited Skill's
    # empty describe_inputs() default, so the step fingerprint never varied
    # with the actual input files -- a swapped trajectory would silently hit
    # a stale cache entry under --resume. This proves the seam is now wired.
    demo_inputs = RmsfSkill().describe_inputs(RmsfParams(demo=True))

    trajectory = tmp_path / "traj.dcd"
    topology = tmp_path / "topo.psf"
    trajectory.write_bytes(b"trajectory-bytes")
    topology.write_bytes(b"topology-bytes")
    real_inputs = RmsfSkill().describe_inputs(RmsfParams(trajectory=trajectory, topology=topology))

    assert demo_inputs != real_inputs
    assert {f.path for f in real_inputs} == {trajectory.resolve(), topology.resolve()}


def test_fingerprint_changes_when_rmsf_trajectory_file_changes(tmp_path: Path) -> None:
    topology = tmp_path / "topo.psf"
    topology.write_bytes(b"topology-bytes")
    trajectory_a = tmp_path / "traj_a.dcd"
    trajectory_a.write_bytes(b"aaa")
    trajectory_b = tmp_path / "traj_b.dcd"
    trajectory_b.write_bytes(b"bbb")

    params_a = RmsfParams(trajectory=trajectory_a, topology=topology)
    params_b = RmsfParams(trajectory=trajectory_b, topology=topology)

    fingerprint_a = compute_step_fingerprint(
        input_files=RmsfSkill().describe_inputs(params_a),
        params=params_a,
        skill_version=RmsfSkill.version,
        backend_name="mdanalysis",
    )
    fingerprint_b = compute_step_fingerprint(
        input_files=RmsfSkill().describe_inputs(params_b),
        params=params_b,
        skill_version=RmsfSkill.version,
        backend_name="mdanalysis",
    )

    assert fingerprint_a != fingerprint_b
