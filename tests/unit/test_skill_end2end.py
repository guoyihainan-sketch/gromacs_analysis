"""Skill.run() contract seam for end2end: per-frame distance between the
first and last atom in the selection.

The demo trajectory is MDAnalysis's own bundled AdK dataset (PSF/DCD, from
the MDAnalysisTests package): 214 alpha carbons under the default selection
is a documented fact about that fixture, not something this code computes.

`distance_mean` is checked against a literal obtained by running
MDAnalysis directly in an independent script (not by re-deriving the
number from this codebase). Other AdK distances are physical invariants.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest

from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend
from gmx_agent.config.settings import Settings
from gmx_agent.core.artifact import ArtifactStore
from gmx_agent.core.errors import UserInputError
from gmx_agent.core.fingerprint import compute_step_fingerprint
from gmx_agent.core.skill import SkillContext, SkillStatus
from gmx_agent.skills.end2end.skill import End2EndParams, End2EndSkill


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
    assert result.units["distance_std"] == "nm"

    assert result.metrics["n_frames"].value == 98
    assert result.metrics["n_frames"].render() == "98"

    # One AdK golden; distances are positive and ordered.
    assert result.metrics["distance_mean"].value == pytest.approx(0.979602, abs=1e-4)
    assert result.metrics["distance_mean"].value > 0
    assert result.metrics["distance_min"].value > 0
    assert result.metrics["distance_max"].value > 0
    assert (
        result.metrics["distance_min"].value
        <= result.metrics["distance_mean"].value
        <= result.metrics["distance_max"].value
    )
    assert result.metrics["distance_std"].value >= 0


def test_rigid_rotation_has_constant_end_to_end_distance(
    ctx: SkillContext, rigid_rotation_system: Callable[..., tuple[Path, Path]]
) -> None:
    """Terminus-to-terminus distance is a shape property; rigid rotation leaves it fixed."""
    topology, trajectory = rigid_rotation_system()
    result = End2EndSkill().run(
        ctx,
        End2EndParams(topology=topology, trajectory=trajectory),
    )
    assert result.metrics["distance_mean"].value > 0
    assert result.metrics["distance_std"].value == pytest.approx(0.0, abs=1e-3)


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


def _write_cross_box_pbc_fixture(tmp_path: Path) -> tuple[Path, Path]:
    """Two-atom system across a periodic box edge (hand-computed MIC).

    Box lengths 100 Å (10 nm). Atoms at (5,5,5) and (95,5,5): raw Cartesian
    separation is 90 Å (9 nm), minimum-image distance is 10 Å (1 nm).
    """
    import MDAnalysis as mda  # noqa: N813
    from MDAnalysis.coordinates.DCD import DCDWriter
    from MDAnalysis.coordinates.memory import MemoryReader
    from MDAnalysis.lib import distances

    topology = tmp_path / "crossbox.pdb"
    trajectory = tmp_path / "crossbox.dcd"
    box = np.array([100.0, 100.0, 100.0, 90.0, 90.0, 90.0], dtype=np.float64)

    frame = np.array([[5.0, 5.0, 5.0], [95.0, 5.0, 5.0]], dtype=np.float32)
    raw_nm = float(np.linalg.norm(frame[0] - frame[1])) / 10.0
    mic_nm = float(distances.distance_array(frame[:1], frame[1:], box=box)[0, 0]) / 10.0
    assert raw_nm == pytest.approx(9.0)
    assert mic_nm == pytest.approx(1.0)

    universe = mda.Universe.empty(n_atoms=2, n_residues=1, atom_resindex=[0, 0])
    universe.add_TopologyAttr("name", ["CA1", "CA2"])
    universe.load_new(frame.reshape(1, 2, 3), format=MemoryReader)
    universe.trajectory.ts.dimensions = box
    universe.atoms.write(topology)

    with DCDWriter(str(trajectory), universe.atoms.n_atoms) as writer:
        for _ts in universe.trajectory:
            universe.trajectory.ts.dimensions = box
            writer.write(universe)

    return topology, trajectory


def test_cross_box_trajectory_uses_minimum_image_distance_not_raw_cartesian(
    ctx: SkillContext, tmp_path: Path
) -> None:

    topology, trajectory = _write_cross_box_pbc_fixture(tmp_path)
    result = End2EndSkill().run(
        ctx,
        End2EndParams(topology=topology, trajectory=trajectory, selection="all"),
    )

    assert result.metrics["distance_mean"].value == pytest.approx(1.0, abs=1e-5)
    assert result.metrics["distance_max"].value == pytest.approx(1.0, abs=1e-5)
    assert result.metrics["distance_min"].value == pytest.approx(1.0, abs=1e-5)


def test_minimum_image_off_reports_raw_cartesian_not_mic(ctx: SkillContext, tmp_path: Path) -> None:
    """Box 10 nm; atoms 9 nm apart along x. MIC is 1 nm; raw Cartesian is 9 nm."""
    topology, trajectory = _write_cross_box_pbc_fixture(tmp_path)
    mic = End2EndSkill().run(
        ctx,
        End2EndParams(topology=topology, trajectory=trajectory, selection="all"),
    )
    raw = End2EndSkill().run(
        ctx,
        End2EndParams(
            topology=topology,
            trajectory=trajectory,
            selection="all",
            minimum_image=False,
        ),
    )

    assert mic.metrics["distance_mean"].value == pytest.approx(1.0, abs=1e-5)
    assert raw.metrics["distance_mean"].value == pytest.approx(9.0, abs=1e-5)
    assert raw.metrics["distance_mean"].value != pytest.approx(
        mic.metrics["distance_mean"].value, abs=1e-5
    )


def _write_near_half_box_fixture(tmp_path: Path) -> tuple[Path, Path]:
    """Two atoms 48 Å apart in a 100 Å cubic box (half-box = 50 Å = 5.0 nm).

    Raw and MIC distances are both 4.8 nm — close to the half-box limit
    where the minimum-image convention becomes ambiguous.
    """
    import MDAnalysis as mda  # noqa: N813
    from MDAnalysis.coordinates.DCD import DCDWriter
    from MDAnalysis.coordinates.memory import MemoryReader

    topology = tmp_path / "nearhalf.pdb"
    trajectory = tmp_path / "nearhalf.dcd"
    box = np.array([100.0, 100.0, 100.0, 90.0, 90.0, 90.0], dtype=np.float64)
    frame = np.array([[0.0, 0.0, 0.0], [48.0, 0.0, 0.0]], dtype=np.float32)
    raw_nm = float(np.linalg.norm(frame[0] - frame[1])) / 10.0
    half_box_nm = 100.0 / 2.0 / 10.0
    assert raw_nm == pytest.approx(4.8)
    assert half_box_nm == pytest.approx(5.0)

    universe = mda.Universe.empty(n_atoms=2, n_residues=1, atom_resindex=[0, 0])
    universe.add_TopologyAttr("name", ["CA1", "CA2"])
    universe.load_new(frame.reshape(1, 2, 3), format=MemoryReader)
    universe.trajectory.ts.dimensions = box
    universe.atoms.write(topology)

    with DCDWriter(str(trajectory), universe.atoms.n_atoms) as writer:
        for _ts in universe.trajectory:
            universe.trajectory.ts.dimensions = box
            writer.write(universe)

    return topology, trajectory


def test_near_half_box_distance_warns_when_minimum_image_is_on(
    ctx: SkillContext, tmp_path: Path
) -> None:
    topology, trajectory = _write_near_half_box_fixture(tmp_path)
    result = End2EndSkill().run(
        ctx,
        End2EndParams(topology=topology, trajectory=trajectory, selection="all"),
    )

    assert result.metrics["distance_mean"].value == pytest.approx(4.8, abs=1e-5)
    assert any(
        "half" in warning.lower() and "box" in warning.lower() for warning in result.warnings
    )


def test_end2end_params_exposes_minimum_image_on_schema() -> None:
    properties = End2EndParams.model_json_schema()["properties"]
    assert "minimum_image" in properties
    assert properties["minimum_image"]["default"] is True


def test_frame_parallel_requested_emits_warning_without_failing(ctx: SkillContext) -> None:
    parallel_ctx = SkillContext(
        backend=ctx.backend,
        settings=ctx.settings,
        trace_id=ctx.trace_id,
        run_dir=ctx.run_dir,
        artifacts=ctx.artifacts,
        frame_parallel=True,
    )
    result = End2EndSkill().run(parallel_ctx, End2EndParams(demo=True))

    assert result.status == SkillStatus.OK
    assert any("does not support frame-level parallel" in warning for warning in result.warnings)


def test_demo_run_uses_one_calc_bonds_not_per_frame_distance_array(
    ctx: SkillContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    from MDAnalysis.lib import distances

    bond_calls: list[int] = []
    array_calls: list[int] = []
    real_bonds = distances.calc_bonds
    real_array = distances.distance_array

    def _spy_bonds(*args: object, **kwargs: object) -> object:
        bond_calls.append(1)
        return real_bonds(*args, **kwargs)

    def _spy_array(*args: object, **kwargs: object) -> object:
        array_calls.append(1)
        return real_array(*args, **kwargs)

    monkeypatch.setattr("gmx_agent.skills.end2end.skill.distances.calc_bonds", _spy_bonds)
    monkeypatch.setattr("gmx_agent.skills.end2end.skill.distances.distance_array", _spy_array)

    result = End2EndSkill().run(ctx, End2EndParams(demo=True))

    assert result.metrics["distance_mean"].value > 0
    assert bond_calls == [1]
    assert array_calls == []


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


def _write_selection_order_vs_termini_fixture(tmp_path: Path) -> tuple[Path, Path]:
    """Three CA atoms: selection order is not resid order (3-4-5 triangle).

    Atom index order (selection): resid 5 at origin, resid 1 at 30 Å x,
    resid 10 at 40 Å y. Selection endpoints are 40 Å (4.0 nm). Termini
    (resid 1 to resid 10) are 50 Å (5.0 nm).
    """
    import MDAnalysis as mda  # noqa: N813
    from MDAnalysis.coordinates.DCD import DCDWriter
    from MDAnalysis.coordinates.memory import MemoryReader

    topology = tmp_path / "reordered.pdb"
    trajectory = tmp_path / "reordered.dcd"
    positions = np.array(
        [
            [0.0, 0.0, 0.0],
            [30.0, 0.0, 0.0],
            [0.0, 40.0, 0.0],
        ],
        dtype=np.float32,
    )
    universe = mda.Universe.empty(
        n_atoms=3,
        n_residues=3,
        n_segments=1,
        atom_resindex=[0, 1, 2],
        residue_segindex=[0, 0, 0],
    )
    universe.add_TopologyAttr("name", ["CA", "CA", "CA"])
    universe.add_TopologyAttr("resname", ["ALA", "ALA", "ALA"])
    universe.add_TopologyAttr("resid", [5, 1, 10])
    universe.add_TopologyAttr("segid", ["A"])
    universe.load_new(positions.reshape(1, 3, 3), format=MemoryReader)
    universe.atoms.write(topology)
    with DCDWriter(str(trajectory), universe.atoms.n_atoms) as writer:
        for _ts in universe.trajectory:
            writer.write(universe)
    return topology, trajectory


def test_termini_mode_uses_resid_order_not_selection_order(
    ctx: SkillContext, tmp_path: Path
) -> None:
    topology, trajectory = _write_selection_order_vs_termini_fixture(tmp_path)
    params = {
        "topology": topology,
        "trajectory": trajectory,
        "selection": "name CA",
    }

    default = End2EndSkill().run(ctx, End2EndParams(**params))
    termini = End2EndSkill().run(
        ctx,
        End2EndParams(**params, mode="termini"),
    )

    assert default.metrics["distance_mean"].value == pytest.approx(4.0, abs=1e-5)
    assert termini.metrics["distance_mean"].value == pytest.approx(5.0, abs=1e-5)


def _write_two_segid_termini_fixture(tmp_path: Path) -> tuple[Path, Path]:
    """Two chains (segid A then B); termini lexsort is A N-term → B C-term.

    A resid 1 at origin, A resid 10 at 10 Å x; B resid 1 at 40 Å y,
    B resid 10 at 50 Å y. Intra-chain ends are 10 Å. Lexsort endpoints
    (A1 → B10) are 50 Å (5.0 nm) — an inter-chain distance.
    """
    import MDAnalysis as mda  # noqa: N813
    from MDAnalysis.coordinates.DCD import DCDWriter
    from MDAnalysis.coordinates.memory import MemoryReader

    topology = tmp_path / "twochain.pdb"
    trajectory = tmp_path / "twochain.dcd"
    positions = np.array(
        [
            [0.0, 0.0, 0.0],
            [10.0, 0.0, 0.0],
            [0.0, 40.0, 0.0],
            [0.0, 50.0, 0.0],
        ],
        dtype=np.float32,
    )
    universe = mda.Universe.empty(
        n_atoms=4,
        n_residues=4,
        n_segments=2,
        atom_resindex=[0, 1, 2, 3],
        residue_segindex=[0, 0, 1, 1],
    )
    universe.add_TopologyAttr("name", ["CA", "CA", "CA", "CA"])
    universe.add_TopologyAttr("resname", ["ALA", "ALA", "ALA", "ALA"])
    universe.add_TopologyAttr("resid", [1, 10, 1, 10])
    universe.add_TopologyAttr("segid", ["A", "B"])
    universe.load_new(positions.reshape(1, 4, 3), format=MemoryReader)
    universe.atoms.write(topology)
    with DCDWriter(str(trajectory), universe.atoms.n_atoms) as writer:
        for _ts in universe.trajectory:
            writer.write(universe)
    return topology, trajectory


def test_termini_mode_on_two_segids_warns_and_keeps_lexsort_distance(
    ctx: SkillContext, tmp_path: Path
) -> None:
    topology, trajectory = _write_two_segid_termini_fixture(tmp_path)
    result = End2EndSkill().run(
        ctx,
        End2EndParams(
            topology=topology,
            trajectory=trajectory,
            selection="name CA",
            mode="termini",
        ),
    )

    assert result.metrics["distance_mean"].value == pytest.approx(5.0, abs=1e-5)
    assert any(
        "inter-chain" in warning.lower() and "first-chain" in warning.lower()
        for warning in result.warnings
    )


def test_termini_mode_on_one_segid_does_not_emit_interchain_warning(
    ctx: SkillContext, tmp_path: Path
) -> None:
    topology, trajectory = _write_selection_order_vs_termini_fixture(tmp_path)
    result = End2EndSkill().run(
        ctx,
        End2EndParams(
            topology=topology,
            trajectory=trajectory,
            selection="name CA",
            mode="termini",
        ),
    )

    assert result.metrics["distance_mean"].value == pytest.approx(5.0, abs=1e-5)
    assert not any("inter-chain" in warning.lower() for warning in result.warnings)
