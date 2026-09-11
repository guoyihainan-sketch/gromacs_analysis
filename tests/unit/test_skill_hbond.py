"""Skill.run() contract seam for hbond: call run() with a constructed
context and params, assert on the returned SkillResult.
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
from gmx_agent.skills.hbond.skill import HbondParams, HbondSkill


@pytest.fixture
def ctx(tmp_path: Path) -> SkillContext:
    return SkillContext(
        backend=MDAnalysisBackend(),
        settings=Settings(),
        trace_id="test-trace",
        run_dir=tmp_path,
        artifacts=ArtifactStore(),
    )


def test_demo_run_reports_hand_checked_values(ctx: SkillContext) -> None:
    result = HbondSkill().run(ctx, HbondParams(demo=True))

    assert result.skill == "hbond"
    assert result.status == SkillStatus.OK
    assert result.backend_used == "mdanalysis"
    assert result.cache_hit is False
    assert result.duration_s > 0

    assert result.metrics["n_frames"].value == 98
    # One AdK golden; counts cannot be negative and must be ordered.
    assert result.metrics["hbond_mean"].value == pytest.approx(110.795918, abs=1e-4)
    assert result.metrics["hbond_min"].value >= 0
    assert result.metrics["hbond_mean"].value >= 0
    assert result.metrics["hbond_max"].value >= 0
    assert (
        result.metrics["hbond_min"].value
        <= result.metrics["hbond_mean"].value
        <= result.metrics["hbond_max"].value
    )
    assert result.metrics["hbond_std"].value >= 0
    assert (
        result.metrics["top_pairs"].render()
        == "ARG71-ASP76 (188), ARG165-GLU161 (174), ARG124-GLU143 (168), "
        "ARG2-ASP104 (165), ARG131-ASP146 (165)"
    )


def test_ca_only_selection_finds_no_hydrogen_bonds(ctx: SkillContext) -> None:
    """Alpha carbons are neither donors nor acceptors; the count must be zero."""
    result = HbondSkill().run(ctx, HbondParams(demo=True, selection="name CA"))
    assert result.metrics["hbond_mean"].value == pytest.approx(0.0, abs=1e-9)
    assert result.metrics["hbond_max"].value == pytest.approx(0.0, abs=1e-9)
    assert result.metrics["hbond_min"].value == pytest.approx(0.0, abs=1e-9)
    assert result.metrics["top_pairs"].render() == "none"


def test_demo_run_produces_timeseries_and_pair_rankings_artifacts(ctx: SkillContext) -> None:
    result = HbondSkill().run(ctx, HbondParams(demo=True))

    assert len(result.artifacts) == 4
    kinds = {artifact.kind for artifact in result.artifacts}
    assert kinds == {"timeseries", "pair_rankings", "table", "plot"}
    for artifact in result.artifacts:
        assert artifact.producer == "hbond"
        assert (ctx.run_dir / artifact.path).exists()

    assert ctx.artifacts.get("timeseries", producer="hbond") is not None
    assert ctx.artifacts.get("pair_rankings", producer="hbond") is not None


def test_demo_run_reports_input_files_with_absolute_paths(ctx: SkillContext) -> None:
    result = HbondSkill().run(ctx, HbondParams(demo=True))

    assert len(result.input_files) == 2
    for input_file in result.input_files:
        assert input_file.path.is_absolute()
        assert input_file.size_bytes > 0


def test_missing_trajectory_path_raises_actionable_user_input_error(
    ctx: SkillContext, tmp_path: Path
) -> None:
    missing = tmp_path / "does-not-exist.xtc"
    params = HbondParams(trajectory=missing, topology=missing)

    with pytest.raises(UserInputError, match="not found"):
        HbondSkill().run(ctx, params)


def test_demo_without_trajectory_or_topology_and_without_demo_flag_is_user_error(
    ctx: SkillContext,
) -> None:
    with pytest.raises(UserInputError):
        HbondSkill().run(ctx, HbondParams())


def test_describe_inputs_differs_between_demo_and_distinct_real_files(
    ctx: SkillContext, tmp_path: Path
) -> None:
    demo_inputs = HbondSkill().describe_inputs(HbondParams(demo=True))

    trajectory = tmp_path / "traj.dcd"
    topology = tmp_path / "topo.psf"
    trajectory.write_bytes(b"trajectory-bytes")
    topology.write_bytes(b"topology-bytes")
    real_inputs = HbondSkill().describe_inputs(
        HbondParams(trajectory=trajectory, topology=topology)
    )

    assert demo_inputs != real_inputs
    assert {f.path for f in real_inputs} == {trajectory.resolve(), topology.resolve()}


def test_fingerprint_changes_when_hbond_trajectory_file_changes(tmp_path: Path) -> None:
    topology = tmp_path / "topo.psf"
    topology.write_bytes(b"topology-bytes")
    trajectory_a = tmp_path / "traj_a.dcd"
    trajectory_a.write_bytes(b"aaa")
    trajectory_b = tmp_path / "traj_b.dcd"
    trajectory_b.write_bytes(b"bbb")

    params_a = HbondParams(trajectory=trajectory_a, topology=topology)
    params_b = HbondParams(trajectory=trajectory_b, topology=topology)

    fingerprint_a = compute_step_fingerprint(
        input_files=HbondSkill().describe_inputs(params_a),
        params=params_a,
        skill_version=HbondSkill.version,
        backend_name="mdanalysis",
    )
    fingerprint_b = compute_step_fingerprint(
        input_files=HbondSkill().describe_inputs(params_b),
        params=params_b,
        skill_version=HbondSkill.version,
        backend_name="mdanalysis",
    )

    assert fingerprint_a != fingerprint_b


def test_supports_frame_parallel_is_declared() -> None:
    assert HbondSkill.supports_frame_parallel is True


def test_default_selection_is_whole_system_not_alpha_carbon() -> None:
    assert HbondParams.model_fields["selection"].default == "all"


def test_protein_selection_excludes_solvent_hydrogen_bonds(
    ctx: SkillContext, tmp_path: Path
) -> None:
    from test_backend_mdanalysis_hbond import _protein_and_solvent_hbond_paths

    topology, trajectory = _protein_and_solvent_hbond_paths(tmp_path)
    result = HbondSkill().run(
        ctx,
        HbondParams(topology=topology, trajectory=trajectory, selection="protein"),
    )

    assert result.metrics["hbond_mean"].value == 1.0
    assert "SOL" not in result.metrics["top_pairs"].render()
