"""PBC heuristic seam: detect likely uncorrected trajectories, warn without aborting."""

from __future__ import annotations

import tracemalloc
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest

from conftest import LIGAND_MASSLESS_NAME, PROTEIN_ATOMS_PER_RESIDUE
from gmx_agent.core.errors import UserInputError
from gmx_agent.core.pbc import (
    COM_JUMP_THRESHOLD_FRACTION,
    MOLECULE_SPAN_THRESHOLD_FRACTION,
    check_pbc_heuristic,
    format_pbc_warning,
)

# Small enough to build in well under a second, large enough that an N x N x 3
# float64 difference array (216 MB here) cannot hide under the limit below.
PBC_MEMORY_PROBE_ATOMS = 3000
PBC_MEMORY_PROBE_LIMIT_BYTES = 32 * 1024 * 1024


def test_com_jump_above_half_box_edge_triggers_warning() -> None:
    # Box 10 nm per side; jump of 6 nm exceeds the 0.5 * 10 = 5 nm threshold.
    com_positions = np.array([[0.0, 0.0, 0.0], [6.0, 0.0, 0.0]])
    box_lengths = np.array([[10.0, 10.0, 10.0], [10.0, 10.0, 10.0]])

    warnings = check_pbc_heuristic(
        com_positions=com_positions,
        box_lengths=box_lengths,
        molecule_spans_nm=None,
    )

    assert len(warnings) == 1
    assert "centre-of-mass jump" in warnings[0]


def test_com_jump_below_threshold_is_silent() -> None:
    com_positions = np.array([[0.0, 0.0, 0.0], [4.0, 0.0, 0.0]])
    box_lengths = np.array([[10.0, 10.0, 10.0], [10.0, 10.0, 10.0]])

    assert (
        check_pbc_heuristic(
            com_positions=com_positions,
            box_lengths=box_lengths,
            molecule_spans_nm=None,
        )
        == []
    )


def test_molecule_span_near_box_size_triggers_warning() -> None:
    com_positions = np.array([[5.0, 5.0, 5.0], [5.0, 5.0, 5.0]])
    box_lengths = np.array([[10.0, 10.0, 10.0], [10.0, 10.0, 10.0]])
    # Span 9.5 nm exceeds 0.9 * 10 = 9 nm threshold.
    molecule_spans = np.array([9.5, 9.5])

    warnings = check_pbc_heuristic(
        com_positions=com_positions,
        box_lengths=box_lengths,
        molecule_spans_nm=molecule_spans,
    )

    assert len(warnings) == 1
    assert "molecule maximum span" in warnings[0]


def test_threshold_constants_are_documented_heuristics() -> None:
    assert 0.0 < COM_JUMP_THRESHOLD_FRACTION < 1.0
    assert 0.0 < MOLECULE_SPAN_THRESHOLD_FRACTION < 1.0


def test_format_pbc_warning_includes_suggested_command() -> None:
    message = format_pbc_warning(
        reason="centre-of-mass jump between adjacent frames",
        topology=Path("top.pdb"),
        trajectory=Path("traj.dcd"),
    )
    assert "gmx trjconv" in message
    assert "top.pdb" in message
    assert "traj.dcd" in message


def test_mdanalysis_backend_check_pbc_on_synthetic_jump(tmp_path: Path) -> None:
    """Integration at the backend seam: a hand-built jump must surface as a warning."""
    import MDAnalysis as mda  # noqa: N813
    from MDAnalysis.coordinates.DCD import DCDWriter
    from MDAnalysis.coordinates.memory import MemoryReader

    n_atoms = 4
    topology = tmp_path / "jump.pdb"
    trajectory = tmp_path / "jump.dcd"

    frame_zero = np.array(
        [
            [1.0, 1.0, 1.0],
            [2.0, 1.0, 1.0],
            [1.0, 2.0, 1.0],
            [1.0, 1.0, 2.0],
        ],
        dtype=np.float32,
    )
    frame_one = frame_zero + np.array([30.0, 0.0, 0.0], dtype=np.float32)

    u = mda.Universe.empty(n_atoms=n_atoms, n_residues=1, atom_resindex=[0] * n_atoms)
    u.add_TopologyAttr("name", ["CA1", "CA2", "CA3", "CA4"])
    u.load_new(np.stack([frame_zero, frame_one]), format=MemoryReader)
    u.trajectory.ts.dimensions = [50.0, 50.0, 50.0, 90.0, 90.0, 90.0]
    u.atoms.write(topology)

    with DCDWriter(str(trajectory), n_atoms) as writer:
        for _ts in u.trajectory:
            u.trajectory.ts.dimensions = [50.0, 50.0, 50.0, 90.0, 90.0, 90.0]
            writer.write(u)

    from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend

    backend = MDAnalysisBackend()
    warnings = backend.check_pbc(topology=topology, trajectory=trajectory)

    assert len(warnings) >= 1
    assert any("gmx trjconv" in warning for warning in warnings)


def test_check_pbc_jump_uses_mass_weighted_com_not_geometric_centre(tmp_path: Path) -> None:
    """Unequal masses: geometric-centre jump stays under the half-box
    threshold, mass-weighted COM does not.

    Box edge 10 Å (1 nm) → jump threshold 5 Å. Light atom stays at the
    origin; heavy atom moves 8 Å. Geometric centre moves 4 Å (silent);
    COM moves 6 Å with masses 1 and 3 (warns).
    """
    import MDAnalysis as mda  # noqa: N813
    from MDAnalysis.coordinates.DCD import DCDWriter
    from MDAnalysis.coordinates.memory import MemoryReader

    from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend

    n_atoms = 2
    topology = tmp_path / "uneven_mass.pdb"
    trajectory = tmp_path / "uneven_mass.dcd"
    frame_zero = np.array([[0.0, 0.0, 0.0], [0.0, 0.0, 0.0]], dtype=np.float32)
    frame_one = np.array([[0.0, 0.0, 0.0], [8.0, 0.0, 0.0]], dtype=np.float32)
    box = [10.0, 10.0, 10.0, 90.0, 90.0, 90.0]

    universe = mda.Universe.empty(n_atoms=n_atoms, n_residues=1, atom_resindex=[0] * n_atoms)
    universe.add_TopologyAttr("name", ["H", "C"])
    universe.add_TopologyAttr("masses", [1.0, 3.0])
    universe.load_new(np.stack([frame_zero, frame_one]), format=MemoryReader)
    universe.trajectory.ts.dimensions = box
    universe.atoms.write(topology)

    with DCDWriter(str(trajectory), n_atoms) as writer:
        for _ts in universe.trajectory:
            universe.trajectory.ts.dimensions = box
            writer.write(universe)

    warnings = MDAnalysisBackend().check_pbc(topology=topology, trajectory=trajectory)

    assert any("centre-of-mass jump" in warning for warning in warnings), warnings


def test_selection_com_angstrom_matches_hand_computed_mass_weighted_centre() -> None:
    import MDAnalysis as mda  # noqa: N813

    from gmx_agent.backends.mdanalysis_backend import _selection_com_angstrom

    universe = mda.Universe.empty(n_atoms=2, n_residues=1, atom_resindex=[0, 0], trajectory=True)
    universe.add_TopologyAttr("masses", [1.0, 3.0])
    universe.add_TopologyAttr("name", ["L", "H"])
    universe.atoms.positions = np.array([[0.0, 0.0, 0.0], [4.0, 0.0, 0.0]], dtype=np.float32)
    com = _selection_com_angstrom(universe.atoms)
    # (1*0 + 3*4) / 4 = 3, not the geometric mean 2.
    assert com == pytest.approx([3.0, 0.0, 0.0])
    assert com != pytest.approx([2.0, 0.0, 0.0])


def _write_synthetic_universe(tmp_path: Path) -> tuple[Path, Path]:
    import MDAnalysis as mda  # noqa: N813
    from MDAnalysis.coordinates.DCD import DCDWriter
    from MDAnalysis.coordinates.memory import MemoryReader

    n_atoms = 4
    topology = tmp_path / "sel.pdb"
    trajectory = tmp_path / "sel.dcd"

    frame = np.array(
        [
            [1.0, 1.0, 1.0],
            [2.0, 1.0, 1.0],
            [1.0, 2.0, 1.0],
            [1.0, 1.0, 2.0],
        ],
        dtype=np.float32,
    )

    u = mda.Universe.empty(n_atoms=n_atoms, n_residues=1, atom_resindex=[0] * n_atoms)
    u.add_TopologyAttr("name", ["CA1", "CA2", "CA3", "CA4"])
    u.load_new(np.stack([frame, frame]), format=MemoryReader)
    u.trajectory.ts.dimensions = [50.0, 50.0, 50.0, 90.0, 90.0, 90.0]
    u.atoms.write(topology)

    with DCDWriter(str(trajectory), n_atoms) as writer:
        for _ts in u.trajectory:
            u.trajectory.ts.dimensions = [50.0, 50.0, 50.0, 90.0, 90.0, 90.0]
            writer.write(u)

    return topology, trajectory


def test_check_pbc_allocates_no_pairwise_distance_matrix(
    solvated_system: Callable[..., tuple[Path, Path]],
) -> None:
    """The molecule span must cost O(N), not O(N^2).

    An N x N x 3 difference array is 216 MB at 3000 atoms and 60 GB at the
    50k atoms of a real solvated system, i.e. a MemoryError on every
    trajectory this tool is meant for. The span itself is a *correct* number
    either way, so only the allocation is worth asserting on.
    """
    from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend

    topology, trajectory = solvated_system(
        n_frames=2, n_residues=PBC_MEMORY_PROBE_ATOMS // PROTEIN_ATOMS_PER_RESIDUE, n_water=0
    )
    backend = MDAnalysisBackend()

    tracemalloc.start()
    try:
        backend.check_pbc(topology=topology, trajectory=trajectory, selection="protein")
        _, peak_bytes = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert peak_bytes < PBC_MEMORY_PROBE_LIMIT_BYTES


@pytest.mark.parametrize("selection", ["all", "protein"])
def test_intact_solvated_box_does_not_trigger_the_molecule_span_warning(
    selection: str, solvated_system: Callable[..., tuple[Path, Path]]
) -> None:
    """The solvent fills the box by definition, so a span taken over a whole
    selection is "close to the box size" on every solvated trajectory ever
    recorded. Only a span taken per molecule can stay quiet here.
    """
    from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend

    topology, trajectory = solvated_system()

    warnings = MDAnalysisBackend().check_pbc(
        topology=topology, trajectory=trajectory, selection=selection
    )

    assert warnings == []


@pytest.mark.parametrize("selection", ["all", "protein"])
def test_broken_solute_triggers_the_molecule_span_warning(
    selection: str, solvated_system: Callable[..., tuple[Path, Path]]
) -> None:
    """The other side of the criterion, and the reason silence alone is not
    enough: a per-molecule span that never fires would leave the test above
    green, as would one measured over the whole selection rather than per
    molecule. `selection="all"` is the case that matters most -- that is what
    every whole-system skill (`hbond`) sends through this check.
    """
    from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend

    topology, trajectory = solvated_system(broken_protein=True)

    warnings = MDAnalysisBackend().check_pbc(
        topology=topology, trajectory=trajectory, selection=selection
    )

    assert any("molecule maximum span" in warning for warning in warnings), warnings


@pytest.mark.parametrize("connectivity", ["none", "partial"])
def test_broken_solute_is_still_flagged_without_usable_bond_records(
    connectivity: str, solvated_system: Callable[..., tuple[Path, Path]]
) -> None:
    """Molecules are named from bond topology, and half the formats this tool
    accepts do not carry it: a bare `.gro` has no bonds, and an ordinary
    `.pdb` carries CONECT for its ligand only, which leaves the solute -- the
    thing that breaks -- as unbonded atoms. Neither may cost the user the
    detection: the bounding box of a named selection answers the same
    question without needing to know where one molecule ends.
    """
    from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend

    topology, trajectory = solvated_system(broken_protein=True, connectivity=connectivity)

    warnings = MDAnalysisBackend().check_pbc(
        topology=topology, trajectory=trajectory, selection="protein"
    )

    assert any("molecule maximum span" in warning for warning in warnings), warnings
    assert any("gmx trjconv" in warning for warning in warnings), warnings


@pytest.mark.parametrize("connectivity", ["none", "partial"])
def test_intact_solute_stays_silent_without_usable_bond_records(
    connectivity: str, solvated_system: Callable[..., tuple[Path, Path]]
) -> None:
    """The other side of the fallback: a bounding box over a compact solute is
    small, so dropping to it must not turn every bond-less topology into a
    warning the user learns to ignore.
    """
    from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend

    topology, trajectory = solvated_system(connectivity=connectivity)

    warnings = MDAnalysisBackend().check_pbc(
        topology=topology, trajectory=trajectory, selection="protein"
    )

    assert warnings == []


@pytest.mark.parametrize(
    ("water_atoms", "virtual_sites"),
    [pytest.param(1, 0, id="coarse-grained"), pytest.param(3, 2, id="tip5p")],
)
def test_particles_that_cannot_be_bonded_are_not_read_as_missing_connectivity(
    water_atoms: int,
    virtual_sites: int,
    solvated_system: Callable[..., tuple[Path, Path]],
) -> None:
    """Whether connectivity is impoverished must not depend on the water model.

    A one-bead coarse-grained solvent and a TIP5P off-atom site are both
    unbonded by construction, not by omission: counting them as unexplained
    drags a flawlessly connected system under any threshold and tells the user
    to supply the complete topology they already supplied.
    """
    from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend

    topology, trajectory = solvated_system(
        broken_protein=True, water_atoms=water_atoms, virtual_sites=virtual_sites
    )

    warnings = MDAnalysisBackend().check_pbc(topology=topology, trajectory=trajectory)

    assert any("molecule maximum span" in warning for warning in warnings), warnings
    assert not any("Limited periodic boundary" in warning for warning in warnings), warnings


def test_ligand_broken_between_two_residues_reports_a_limited_check(
    solvated_system: Callable[..., tuple[Path, Path]],
) -> None:
    """The residual limit, stated as behaviour rather than as prose.

    A ligand spread over two residues and split between them leaves both
    residues compact, so residue grouping honestly has nothing to say, and it
    is unbonded, so molecule grouping cannot see it either. The span criterion
    is silent and is entitled to be -- but the check was incomplete, and the
    user has to be told that rather than reading silence as a clean bill of
    health.
    """
    from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend

    topology, trajectory = solvated_system(
        unbonded_ions=True, ligand_residues=2, broken_ligand=True
    )

    warnings = MDAnalysisBackend().check_pbc(topology=topology, trajectory=trajectory)

    assert any("Limited periodic boundary" in warning for warning in warnings), warnings


def test_ligand_whose_atoms_have_no_guessable_element_still_counts_as_unexplained(
    solvated_system: Callable[..., tuple[Path, Path]],
) -> None:
    """Mass zero means two different things and only one of them is exempt.

    MDAnalysis guesses mass 0 for any atom name it cannot map to an element,
    which is exactly what an unparameterised ligand looks like coming back in
    from a `.pdb`. Excluding it as if it were a virtual site reports flawless
    connectivity over a topology that does not identify the one molecule that
    matters. A virtual site shares its residue with atoms that do have mass;
    an unguessable one does not, and that is the discriminator.
    """
    from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend

    topology, trajectory = solvated_system(
        unbonded_ions=True,
        ligand_residues=2,
        ligand_name=LIGAND_MASSLESS_NAME,
        broken_ligand=True,
    )

    warnings = MDAnalysisBackend().check_pbc(topology=topology, trajectory=trajectory)

    assert any("Limited periodic boundary" in warning for warning in warnings), warnings


def test_sound_topology_reports_neither_a_warning_nor_a_limited_check(
    solvated_system: Callable[..., tuple[Path, Path]],
) -> None:
    """The complement: complete connectivity over an intact system must stay
    entirely silent, or the limited-check notice becomes a nag on every run.
    """
    from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend

    topology, trajectory = solvated_system(unbonded_ions=True)

    assert MDAnalysisBackend().check_pbc(topology=topology, trajectory=trajectory) == []


def test_broken_ligand_among_unbonded_ions_is_not_passed_as_clean(
    solvated_system: Callable[..., tuple[Path, Path]],
) -> None:
    """Connectivity can be sound over most of a system and still leave the one
    molecule that breaks unbonded -- a ligand a force field had no parameters
    for, among counterions that are unbonded for the honest reason that they
    are single atoms.

    Fragments cannot tell those two apart, but residues can: an ion is one
    atom and reads as span 0, while the ligand is one residue and reads as the
    width of the box.
    """
    from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend

    topology, trajectory = solvated_system(
        unbonded_ions=True, ligand_residues=1, broken_ligand=True
    )

    warnings = MDAnalysisBackend().check_pbc(topology=topology, trajectory=trajectory)

    assert any("molecule maximum span" in warning for warning in warnings), warnings


def test_unbonded_ions_alone_do_not_trigger_the_span_warning(
    solvated_system: Callable[..., tuple[Path, Path]],
) -> None:
    """The other side of the residue grouping: counterions dispersed through
    the box are the reason a span over all unbonded atoms is unusable, and are
    exactly what one-atom residues make harmless.
    """
    from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend

    topology, trajectory = solvated_system(unbonded_ions=True)

    warnings = MDAnalysisBackend().check_pbc(topology=topology, trajectory=trajectory)

    assert warnings == []


@pytest.mark.parametrize("connectivity", ["none", "partial"])
def test_whole_system_selection_says_the_span_criterion_was_skipped(
    connectivity: str, solvated_system: Callable[..., tuple[Path, Path]]
) -> None:
    """The one case with no fallback available: the bounding box of the whole
    system is the box. Skipping the criterion is then the honest answer, but
    only if the user is told -- and "bonds are present" is not the same as
    "molecules are identifiable", which is why partial CONECT belongs here
    and not on the trusted path.
    """
    from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend

    topology, trajectory = solvated_system(broken_protein=True, connectivity=connectivity)

    warnings = MDAnalysisBackend().check_pbc(topology=topology, trajectory=trajectory)

    assert any("Limited periodic boundary" in warning for warning in warnings), warnings


def test_check_pbc_raises_user_input_error_on_invalid_selection_syntax(tmp_path: Path) -> None:
    """check_pbc must translate MDAnalysis's SelectionError the same way
    compute_rmsd/compute_rmsf/compute_gyrate do (_select_atoms_or_raise),
    not let it escape as a bare SelectionError -> InternalError."""
    from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend

    topology, trajectory = _write_synthetic_universe(tmp_path)
    backend = MDAnalysisBackend()

    with pytest.raises(UserInputError, match="Invalid --selection"):
        backend.check_pbc(
            topology=topology, trajectory=trajectory, selection="this is not )( valid"
        )


def test_check_pbc_raises_user_input_error_on_selection_matching_no_atoms(tmp_path: Path) -> None:
    """Aligning check_pbc to the compute paths: an empty match is a user
    error (bad --selection), not a silent no-op that hides the same problem
    _select_atoms_or_raise flags everywhere else."""
    from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend

    topology, trajectory = _write_synthetic_universe(tmp_path)
    backend = MDAnalysisBackend()

    with pytest.raises(UserInputError, match="matched no atoms"):
        backend.check_pbc(topology=topology, trajectory=trajectory, selection="resname NOPE")


def _memory_jump_universe(
    *, n_frames: int, first_frame_unboxed: bool = False, unboxed_all: bool = False
) -> object:
    import MDAnalysis as mda  # noqa: N813
    from MDAnalysis.coordinates.memory import MemoryReader

    n_atoms = 4
    frame_zero = np.array(
        [
            [1.0, 1.0, 1.0],
            [2.0, 1.0, 1.0],
            [1.0, 2.0, 1.0],
            [1.0, 1.0, 2.0],
        ],
        dtype=np.float32,
    )
    frames = [frame_zero]
    for frame_index in range(1, n_frames):
        if frame_index == n_frames - 1:
            frames.append(frame_zero + np.array([30.0, 0.0, 0.0], dtype=np.float32))
        else:
            frames.append(frame_zero.copy())
    universe = mda.Universe.empty(n_atoms=n_atoms, n_residues=1, atom_resindex=[0] * n_atoms)
    universe.add_TopologyAttr("name", ["CA1", "CA2", "CA3", "CA4"])
    universe.add_TopologyAttr("mass", [12.011] * n_atoms)
    universe.load_new(np.stack(frames), format=MemoryReader)
    box = [50.0, 50.0, 50.0, 90.0, 90.0, 90.0]
    for frame_index, ts in enumerate(universe.trajectory):
        if unboxed_all or (first_frame_unboxed and frame_index == 0):
            ts.dimensions = None
        else:
            ts.dimensions = box
    universe.trajectory[0]
    return universe


def test_check_pbc_skips_unboxed_first_frame_and_still_checks_later_boxed_frames(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from gmx_agent.backends import mdanalysis_backend as backend_module
    from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend

    universe = _memory_jump_universe(n_frames=3, first_frame_unboxed=True)
    monkeypatch.setattr(
        backend_module.mda,
        "Universe",
        lambda *_args, **_kwargs: universe,
    )

    warnings = MDAnalysisBackend().check_pbc(
        topology=tmp_path / "top.pdb",
        trajectory=tmp_path / "traj.dcd",
    )

    assert any("gmx trjconv" in warning for warning in warnings), warnings
    assert any("skipped" in warning.lower() and "1" in warning for warning in warnings), warnings


def test_check_pbc_all_unboxed_frames_warns_and_returns_no_pbc_reasons(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from gmx_agent.backends import mdanalysis_backend as backend_module
    from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend

    universe = _memory_jump_universe(n_frames=2, unboxed_all=True)
    monkeypatch.setattr(
        backend_module.mda,
        "Universe",
        lambda *_args, **_kwargs: universe,
    )

    warnings = MDAnalysisBackend().check_pbc(
        topology=tmp_path / "top.pdb",
        trajectory=tmp_path / "traj.dcd",
    )

    assert any("skipped" in warning.lower() and "2" in warning for warning in warnings), warnings
    assert not any("gmx trjconv" in warning for warning in warnings)


def test_check_pbc_on_boxed_demo_dataset_runs_heuristics_not_boxless_skip() -> None:
    """The AdK PSF/DCD `--demo` has no unit cell, so check_pbc only reports
    the boxless skip. The boxed MDAnalysisTests coordinates (test.gro +
    test.xtc) carry a cell and a known centre-of-mass jump; that is the
    additive path that actually exercises the heuristics.
    """
    from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend
    from gmx_agent.core.input_resolution import resolve_boxed_demo_trajectory_files

    topology, trajectory = resolve_boxed_demo_trajectory_files()
    warnings = MDAnalysisBackend().check_pbc(topology=topology, trajectory=trajectory)

    assert topology.name == "test.gro"
    assert trajectory.name == "test.xtc"
    assert not any("no frames had a box to check" in warning for warning in warnings), warnings
    assert any("centre-of-mass jump" in warning for warning in warnings), warnings
    assert any("gmx trjconv" in warning for warning in warnings), warnings
