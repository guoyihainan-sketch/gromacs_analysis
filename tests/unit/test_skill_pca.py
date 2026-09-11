"""Skill.run() contract seam for pca: call run() with a constructed
context and params, assert on the returned SkillResult. Public interface
only -- mirrors tests/unit/test_skill_rmsf.py's structure.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest

from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend
from gmx_agent.config.settings import Settings
from gmx_agent.core.artifact import ArtifactStore
from gmx_agent.core.errors import UserInputError
from gmx_agent.core.skill import SkillContext, SkillStatus
from gmx_agent.skills.pca.skill import PcaParams, PcaSkill

# A rigid body has no internal motion at all, so an alignment-removed
# projection should collapse to a point. The tolerance only has to absorb
# single-precision coordinate storage and the superposition solver.
RIGID_PROJECTION_TOLERANCE_NM = 1e-3
# Half a nanometre of apparent spread is far beyond that tolerance and is
# only reachable if rigid-body rotation is still in the coordinates.
RIGID_BODY_MOTION_FLOOR_NM = 0.5


@pytest.fixture
def ctx(tmp_path: Path) -> SkillContext:
    return SkillContext(
        backend=MDAnalysisBackend(),
        settings=Settings(),
        trace_id="test-trace",
        run_dir=tmp_path,
        artifacts=ArtifactStore(),
    )


def test_demo_run_reports_variance_fractions_and_cumulated_variance(ctx: SkillContext) -> None:
    result = PcaSkill().run(ctx, PcaParams(demo=True, n_components=5))

    assert result.skill == "pca"
    assert result.status == SkillStatus.OK
    assert result.backend_used == "mdanalysis"
    assert result.duration_s > 0

    assert result.metrics["n_components"].value == 5
    assert result.metrics["n_frames"].value == 98

    fractions = [
        float(result.metrics[f"pc{index}_variance_fraction"].value) for index in range(1, 6)
    ]
    cumulative = [
        float(result.metrics[f"pc{index}_cumulated_variance"].value) for index in range(1, 6)
    ]

    assert sum(fractions) == pytest.approx(cumulative[-1], abs=1e-9)
    assert fractions == sorted(fractions, reverse=True)
    assert cumulative == sorted(cumulative)
    assert all(0.0 <= fraction <= 1.0 for fraction in fractions)
    assert all(0.0 <= value <= 1.0 + 1e-9 for value in cumulative)
    assert cumulative[-1] <= 1.0 + 1e-9

    # One AdK golden. PC1's fraction equals its own cumulative by construction
    # of differencing; that identity is an invariant, not a second golden.
    assert fractions[0] == pytest.approx(0.904496, abs=1e-4)
    assert fractions[0] == pytest.approx(cumulative[0], abs=1e-9)


def test_full_rank_cumulative_variance_reaches_one(
    ctx: SkillContext, rigid_rotation_system: Callable[..., tuple[Path, Path]]
) -> None:
    """Variance fractions lie in [0, 1]; a full-rank fit's last cumulative is 1.

    Alignment is off so the rigid rotation supplies real covariance; 12 atoms
    and 30 frames keep the rank small (n_frames - 1).
    """
    topology, trajectory = rigid_rotation_system()
    result = PcaSkill().run(
        ctx,
        PcaParams(
            topology=topology,
            trajectory=trajectory,
            align=False,
            n_components=29,
        ),
    )
    n_components = int(result.metrics["n_components"].value)
    fractions = [
        float(result.metrics[f"pc{index}_variance_fraction"].value)
        for index in range(1, n_components + 1)
    ]
    last = float(result.metrics[f"pc{n_components}_cumulated_variance"].value)
    # Near-singular covariance (one rotation axis) yields ~1e-10 negatives.
    assert all(-1e-8 <= fraction <= 1.0 + 1e-8 for fraction in fractions)
    assert last == pytest.approx(1.0, abs=1e-6)


def test_variance_fraction_is_independent_of_n_components(ctx: SkillContext) -> None:
    """Regression guard for the bug where `variance_fraction` was normalized
    to the sum over the *retained* components: shrinking `n_components`
    changed `pc1_variance_fraction` (up to reporting 100% at n_components=1)
    even though PC1's real contribution to the full-spectrum variance can't
    change. `cumulated_variance` is MDAnalysis's own full-spectrum figure and
    was never affected by this bug, so it is the independent source of truth
    here.
    """
    result_few = PcaSkill().run(ctx, PcaParams(demo=True, n_components=1))
    result_many = PcaSkill().run(ctx, PcaParams(demo=True, n_components=5))

    assert result_few.metrics["pc1_variance_fraction"].value == pytest.approx(
        result_many.metrics["pc1_variance_fraction"].value, abs=1e-9
    )
    assert result_few.metrics["pc1_variance_fraction"].value == pytest.approx(
        result_few.metrics["pc1_cumulated_variance"].value, abs=1e-9
    )


def test_demo_run_produces_variance_and_projection_artifacts(ctx: SkillContext) -> None:
    result = PcaSkill().run(ctx, PcaParams(demo=True, n_components=5))

    assert len(result.artifacts) == 4
    kinds = {artifact.kind for artifact in result.artifacts}
    assert kinds == {"pca_variance", "pca_projection", "table", "plot"}

    variance = next(artifact for artifact in result.artifacts if artifact.kind == "pca_variance")
    projection = next(
        artifact for artifact in result.artifacts if artifact.kind == "pca_projection"
    )
    assert variance.producer == "pca"
    assert projection.producer == "pca"
    assert variance.units is None
    assert projection.units == "nm"
    assert (ctx.run_dir / variance.path).exists()
    assert (ctx.run_dir / projection.path).exists()

    assert ctx.artifacts.get("pca_variance") is variance
    assert ctx.artifacts.get("pca_projection") is projection


def _projection_spans_nm(ctx: SkillContext, result_artifacts: list) -> dict[str, float]:
    projection = next(
        artifact for artifact in result_artifacts if artifact.kind == "pca_projection"
    )
    payload = json.loads((ctx.run_dir / projection.path).read_text())
    return {name: max(values) - min(values) for name, values in payload["projection_nm"].items()}


def test_rigid_rotation_projects_to_a_single_point(
    ctx: SkillContext, rigid_rotation_system: Callable[..., tuple[Path, Path]]
) -> None:
    """A body that only rotates has zero internal variance, so every frame
    must land on the same spot in PC space once rigid-body motion is removed.
    """
    topology, trajectory = rigid_rotation_system()
    result = PcaSkill().run(ctx, PcaParams(topology=topology, trajectory=trajectory))

    spans = _projection_spans_nm(ctx, result.artifacts)
    for component, span in spans.items():
        assert span == pytest.approx(0.0, abs=RIGID_PROJECTION_TOLERANCE_NM), component


def test_no_align_escape_hatch_keeps_rigid_body_motion(
    ctx: SkillContext, rigid_rotation_system: Callable[..., tuple[Path, Path]]
) -> None:
    """The opt-out has to actually opt out: with alignment disabled the same
    rigid rotation is the only motion left to describe, so it must dominate.
    """
    topology, trajectory = rigid_rotation_system()
    result = PcaSkill().run(ctx, PcaParams(topology=topology, trajectory=trajectory, align=False))

    spans = _projection_spans_nm(ctx, result.artifacts)
    assert spans["pc1"] > RIGID_BODY_MOTION_FLOOR_NM


def test_alignment_is_on_by_default() -> None:
    assert PcaParams().align is True


def test_request_frame_parallel_emits_warning_and_runs_serially(ctx: SkillContext) -> None:
    parallel_ctx = SkillContext(
        backend=ctx.backend,
        settings=ctx.settings,
        trace_id=ctx.trace_id,
        run_dir=ctx.run_dir,
        artifacts=ctx.artifacts,
        frame_parallel=True,
    )
    result = PcaSkill().run(parallel_ctx, PcaParams(demo=True))

    assert result.status == SkillStatus.OK
    assert len(result.warnings) == 1
    assert "does not support frame-level parallel" in result.warnings[0]


def test_params_do_not_expose_force_parallel_bypass_flags() -> None:
    forbidden = {"force_serial", "bypass_parallel_check", "force_parallel"}
    assert forbidden.isdisjoint(PcaParams.model_fields)


def test_skill_declares_no_frame_parallel_support() -> None:
    assert PcaSkill.supports_frame_parallel is False


def test_missing_trajectory_path_raises_actionable_user_input_error(
    ctx: SkillContext, tmp_path: Path
) -> None:
    missing = tmp_path / "does-not-exist.xtc"
    params = PcaParams(trajectory=missing, topology=missing)

    with pytest.raises(UserInputError, match="not found"):
        PcaSkill().run(ctx, params)


def test_demo_without_trajectory_or_topology_and_without_demo_flag_is_user_error(
    ctx: SkillContext,
) -> None:
    with pytest.raises(UserInputError):
        PcaSkill().run(ctx, PcaParams())


def _write_single_frame_ca_trajectory(tmp_path: Path) -> tuple[Path, Path]:
    import MDAnalysis as mda  # noqa: N813
    from MDAnalysis.coordinates.DCD import DCDWriter
    from MDAnalysis.coordinates.memory import MemoryReader

    n_atoms = 4
    topology = tmp_path / "one_frame.pdb"
    trajectory = tmp_path / "one_frame.dcd"
    positions = np.array(
        [
            [1.0, 1.0, 1.0],
            [2.0, 1.0, 1.0],
            [1.0, 2.0, 1.0],
            [1.0, 1.0, 2.0],
        ],
        dtype=np.float32,
    )
    universe = mda.Universe.empty(
        n_atoms=n_atoms,
        n_residues=n_atoms,
        atom_resindex=list(range(n_atoms)),
    )
    universe.add_TopologyAttr("name", ["CA"] * n_atoms)
    universe.add_TopologyAttr("resname", ["ALA"] * n_atoms)
    universe.add_TopologyAttr("resid", list(range(1, n_atoms + 1)))
    universe.load_new(positions.reshape(1, n_atoms, 3), format=MemoryReader)
    universe.atoms.write(topology)
    with DCDWriter(str(trajectory), n_atoms) as writer:
        for _ts in universe.trajectory:
            writer.write(universe)
    return topology, trajectory


def test_single_frame_trajectory_is_user_input_error_not_nan_variance(
    ctx: SkillContext, tmp_path: Path
) -> None:
    topology, trajectory = _write_single_frame_ca_trajectory(tmp_path)

    with pytest.raises(UserInputError, match="frame"):
        PcaSkill().run(
            ctx,
            PcaParams(topology=topology, trajectory=trajectory, selection="protein and name CA"),
        )
