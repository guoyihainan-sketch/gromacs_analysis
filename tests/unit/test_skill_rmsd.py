"""Skill.run() contract seam: call run() with a constructed context and params,
assert on the returned SkillResult. Public interface only.

The demo trajectory is MDAnalysis's own bundled AdK dataset (PSF/DCD, from the
MDAnalysisTests package). Two of the assertions below are independent of this
module's own arithmetic:

- `n_frames == 98` is a documented fact about that fixture (MDAnalysis's own
  test suite / user guide), not something this code computes.
- `rmsd_min` is ~0 nm because RMSD of a frame against itself is exactly zero
  by definition, and frame 0 (compared to the frame-0 reference) is the global
  minimum for this trajectory -- true regardless of how the RMSD math is
  implemented.

`rmsd_mean` is checked against a literal obtained by running MDAnalysis's
own `analysis.rms.RMSD` directly in an independent script (the same
approach as MDAnalysis's official RMSD user-guide tutorial), not by
re-deriving the number from this codebase. Other AdK RMSD statistics
are physical invariants (non-negative, ordered).
"""

from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest

from gmx_agent.backends.base import RmsdBackendResult
from gmx_agent.backends.gmx_backend import GmxBackend
from gmx_agent.backends.gmx_subprocess import GmxCommandResult
from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend
from gmx_agent.config.settings import Settings
from gmx_agent.core.artifact import ArtifactStore
from gmx_agent.core.errors import UserInputError
from gmx_agent.core.skill import SkillContext, SkillStatus
from gmx_agent.skills.rmsd.skill import RmsdParams, RmsdSkill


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
    result = RmsdSkill().run(ctx, RmsdParams(demo=True))

    assert result.skill == "rmsd"
    assert result.status == SkillStatus.OK
    assert result.backend_used == "mdanalysis"
    assert result.cache_hit is False
    assert result.duration_s > 0

    assert result.units["rmsd_mean"] == "nm"
    assert result.units["rmsd_max"] == "nm"
    assert result.units["rmsd_min"] == "nm"
    assert result.units["rmsd_std"] == "nm"

    # independent literal: fixed size of the fixture
    assert result.metrics["n_frames"].value == 98
    assert result.metrics["n_frames"].render() == "98"

    # frame vs. itself is 0 by definition
    assert result.metrics["rmsd_min"].value == pytest.approx(0.0, abs=1e-4)

    # One AdK golden; max/std are ordering invariants, not six-digit pins.
    assert result.metrics["rmsd_mean"].value == pytest.approx(0.43788399, abs=1e-4)
    assert result.metrics["rmsd_mean"].value >= 0
    assert (
        result.metrics["rmsd_min"].value
        <= result.metrics["rmsd_mean"].value
        <= result.metrics["rmsd_max"].value
    )
    assert result.metrics["rmsd_std"].value >= 0

    assert result.metrics["converged"].render() == "no"


def test_aligned_rigid_rotation_has_near_zero_rmsd(
    ctx: SkillContext, rigid_rotation_system: Callable[..., tuple[Path, Path]]
) -> None:
    """After superposition, a rigid rotor has no conformational RMSD."""
    topology, trajectory = rigid_rotation_system()
    result = RmsdSkill().run(
        ctx,
        RmsdParams(topology=topology, trajectory=trajectory),
    )
    assert result.metrics["rmsd_mean"].value == pytest.approx(0.0, abs=1e-3)
    assert result.metrics["rmsd_max"].value == pytest.approx(0.0, abs=1e-3)


def test_demo_run_produces_one_timeseries_artifact_written_under_run_dir(
    ctx: SkillContext,
) -> None:
    result = RmsdSkill().run(ctx, RmsdParams(demo=True))

    assert len(result.artifacts) == 3
    kinds = {artifact.kind for artifact in result.artifacts}
    assert kinds == {"timeseries", "table", "plot"}
    artifact = next(a for a in result.artifacts if a.kind == "timeseries")
    assert artifact.kind == "timeseries"
    assert artifact.producer == "rmsd"
    assert artifact.units == "nm"
    assert (ctx.run_dir / artifact.path).exists()

    # ArtifactStore is the same object the skill was handed via ctx --
    # producing an artifact must register it there too.
    assert ctx.artifacts.get("timeseries") is artifact


def test_demo_run_reports_input_files_with_absolute_paths(ctx: SkillContext) -> None:
    result = RmsdSkill().run(ctx, RmsdParams(demo=True))

    assert len(result.input_files) == 2
    for input_file in result.input_files:
        assert input_file.path.is_absolute()
        assert input_file.size_bytes > 0


def test_missing_trajectory_path_raises_actionable_user_input_error(
    ctx: SkillContext, tmp_path: Path
) -> None:
    missing = tmp_path / "does-not-exist.xtc"
    params = RmsdParams(trajectory=missing, topology=missing)

    with pytest.raises(UserInputError, match="not found"):
        RmsdSkill().run(ctx, params)


def test_demo_without_trajectory_or_topology_and_without_demo_flag_is_user_error(
    ctx: SkillContext,
) -> None:
    with pytest.raises(UserInputError):
        RmsdSkill().run(ctx, RmsdParams())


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


def test_single_frame_trajectory_does_not_claim_rmsd_convergence(
    ctx: SkillContext, tmp_path: Path
) -> None:
    topology, trajectory = _write_single_frame_ca_trajectory(tmp_path)

    result = RmsdSkill().run(
        ctx,
        RmsdParams(topology=topology, trajectory=trajectory, selection="protein and name CA"),
    )

    assert result.metrics["n_frames"].value == 1
    assert result.metrics["converged"].render() == "no"
    assert any(
        "frames insufficient or trajectory has no displacement" in warning
        and "convergence was not assessed" in warning
        for warning in result.warnings
    )


def test_converged_flips_when_hand_computed_tail_cv_crosses_threshold(
    ctx: SkillContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 8 frames; default tail is the last 4: [1.0, 1.0, 1.0, 1.3]
    # population mean = 4.3/4 = 1.075
    # population variance = (3*(1.0-1.075)^2 + (1.3-1.075)^2) / 4 = 0.016875
    # population std = sqrt(0.016875) = 0.1299038105676658
    # CV = 0.1299038105676658 / 1.075 = 0.1208416842480612
    series = [0.5, 0.6, 0.7, 0.8, 1.0, 1.0, 1.0, 1.3]
    monkeypatch.setattr(
        ctx.backend,
        "compute_rmsd",
        lambda *_args, **_kwargs: RmsdBackendResult(rmsd_nm=series),
    )

    below = RmsdSkill().run(
        ctx,
        RmsdParams(demo=True, convergence_cv_threshold=0.12),
    )
    above = RmsdSkill().run(
        ctx,
        RmsdParams(demo=True, convergence_cv_threshold=0.13),
    )

    assert below.metrics["converged"].render() == "no"
    assert above.metrics["converged"].render() == "yes"


def test_converged_uses_parameterized_tail_fraction(
    ctx: SkillContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Whole series [0.5, 2.0, 0.5, 2.0, 1.0, 1.0, 1.0, 1.0]:
    # default tail (last 4) is flat: mean=1.0, pstdev=0, CV=0 → converged at 0.1
    # full series: mean=9.0/8=1.125
    # sst = 2*(0.5-1.125)^2 + 2*(2.0-1.125)^2 + 4*(1.0-1.125)^2
    #     = 2*0.390625 + 2*0.765625 + 4*0.015625
    #     = 0.78125 + 1.53125 + 0.0625 = 2.375
    # pstdev = sqrt(2.375/8) = sqrt(0.296875) = 0.544861449545
    # CV = 0.544861449545 / 1.125 = 0.484321288484 > 0.1
    series = [0.5, 2.0, 0.5, 2.0, 1.0, 1.0, 1.0, 1.0]
    monkeypatch.setattr(
        ctx.backend,
        "compute_rmsd",
        lambda *_args, **_kwargs: RmsdBackendResult(rmsd_nm=series),
    )

    default_half = RmsdSkill().run(ctx, RmsdParams(demo=True))
    full_window = RmsdSkill().run(
        ctx,
        RmsdParams(demo=True, convergence_tail_fraction=1.0),
    )

    assert default_half.metrics["converged"].render() == "yes"
    assert full_window.metrics["converged"].render() == "no"


def test_empty_rmsd_series_from_backend_is_user_input_error(
    ctx: SkillContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        ctx.backend,
        "compute_rmsd",
        lambda *_args, **_kwargs: RmsdBackendResult(rmsd_nm=[]),
    )

    with pytest.raises(UserInputError, match="empty"):
        RmsdSkill().run(ctx, RmsdParams(demo=True))


def test_empty_rmsd_series_leaves_no_skill_artifacts(
    ctx: SkillContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        ctx.backend,
        "compute_rmsd",
        lambda *_args, **_kwargs: RmsdBackendResult(rmsd_nm=[]),
    )

    with pytest.raises(UserInputError, match="empty"):
        RmsdSkill().run(ctx, RmsdParams(demo=True))

    skill_dir = ctx.run_dir / "artifacts" / "rmsd"
    leftover = list(skill_dir.iterdir()) if skill_dir.exists() else []
    assert leftover == []


# Independent literal: return value of
# approximate_selection_warning("protein and name CA").
_DEFAULT_CA_SELECTION_WARNING = (
    "gmx backend uses approximate index-group mapping for selection "
    "'protein and name CA': boolean operators cannot be translated to preset "
    "index groups; the GROMACS 'C-alpha' index group may include non-protein "
    "CA atoms. Results may differ from the MDAnalysis backend."
)


def test_ref_frame_is_a_params_field_and_appears_on_help() -> None:
    from typer.testing import CliRunner

    from gmx_agent.cli.main import app

    assert "ref_frame" in RmsdParams.model_fields
    assert RmsdParams.model_fields["ref_frame"].default == 0

    help_result = CliRunner().invoke(app, ["run", "rmsd", "--help"])
    assert help_result.exit_code == 0, help_result.output
    assert "--ref-frame" in help_result.stdout


def _write_breathing_system(tmp_path: Path) -> tuple[Path, Path]:
    """Two-frame uniform scale; mass-weighted RMSD is 0.0200444 nm (hand-worked)."""
    import MDAnalysis as mda  # noqa: N813

    heavy = 1.0
    light = 10.0
    scale = 1.1
    box_edge = 60.0
    reference = np.array(
        [
            [heavy, 0.0, 0.0],
            [-heavy, 0.0, 0.0],
            [0.0, light, 0.0],
            [0.0, -light, 0.0],
        ],
        dtype=np.float32,
    )
    universe = mda.Universe.empty(
        n_atoms=4, n_residues=4, atom_resindex=np.arange(4), trajectory=True
    )
    universe.add_TopologyAttr("name", ["SD", "SD", "HA", "HA"])
    universe.add_TopologyAttr("type", ["S", "S", "H", "H"])
    universe.add_TopologyAttr("element", ["S", "S", "H", "H"])
    universe.add_TopologyAttr("resname", ["ALA"] * 4)
    universe.add_TopologyAttr("resid", [1, 2, 3, 4])
    universe.add_TopologyAttr("segid", ["A"])
    box = [box_edge] * 3 + [90.0] * 3
    universe.atoms.positions = reference
    universe.dimensions = box
    topology = tmp_path / "breathing.pdb"
    universe.atoms.write(str(topology))
    trajectory = tmp_path / "breathing.dcd"
    with mda.Writer(str(trajectory), n_atoms=4) as writer:
        for positions in (reference, reference * scale):
            universe.atoms.positions = positions
            universe.dimensions = box
            writer.write(universe.atoms)
    return topology, trajectory


def test_ref_frame_one_swaps_the_zero_rmsd_frame(ctx: SkillContext, tmp_path: Path) -> None:
    # Independent of this module: 0.1 * sqrt((2*32.06*1 + 2*1.008*100) /
    # (2*32.06 + 2*1.008)) Å = 0.0200444 nm. Do not mock compute_rmsd.
    import json

    topology, trajectory = _write_breathing_system(tmp_path)
    result = RmsdSkill().run(
        ctx,
        RmsdParams(topology=topology, trajectory=trajectory, selection="all", ref_frame=1),
    )

    assert result.status == SkillStatus.OK
    payload_path = ctx.run_dir / next(a.path for a in result.artifacts if a.kind == "timeseries")
    payload = json.loads(payload_path.read_text(encoding="utf-8"))
    rmsd_nm = payload["rmsd_nm"]
    assert rmsd_nm[1] == pytest.approx(0.0, abs=1e-6)
    assert rmsd_nm[0] == pytest.approx(0.0200444, abs=1e-6)


def test_gmx_approximate_selection_warning_reaches_skill_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    top = tmp_path / "system.tpr"
    top.write_text("stub")
    ndx = tmp_path / "system.ndx"
    ndx.write_text("[ Protein ]\n 1\n[ Backbone ]\n 2\n[ C-alpha ]\n 3\n")
    traj = tmp_path / "traj.xtc"
    traj.write_text("stub")

    def fake_run(
        args: list[str],
        *,
        stdin: str,
        timeout_s: float | None = None,
        capture_max_bytes: int | None = None,
        cwd: Path | None = None,
    ) -> GmxCommandResult:
        Path(args[args.index("-o") + 1]).write_text(
            "\n".join(f"{float(i)} 0.{i + 1}" for i in range(8)) + "\n"
        )
        return GmxCommandResult(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("gmx_agent.backends.gmx_backend.run_gmx_command", fake_run)

    ctx = SkillContext(
        backend=GmxBackend(),
        settings=Settings(),
        trace_id="test-trace",
        run_dir=tmp_path,
        artifacts=ArtifactStore(),
    )
    result = RmsdSkill().run(
        ctx,
        RmsdParams(topology=top, trajectory=traj, selection="protein and name CA"),
    )

    assert _DEFAULT_CA_SELECTION_WARNING in result.warnings
