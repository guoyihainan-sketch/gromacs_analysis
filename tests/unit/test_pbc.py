"""PBC heuristic seam: detect likely uncorrected trajectories, warn without aborting."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from gmx_agent.core.errors import UserInputError
from gmx_agent.core.pbc import (
    COM_JUMP_THRESHOLD_FRACTION,
    MOLECULE_SPAN_THRESHOLD_FRACTION,
    check_pbc_heuristic,
    format_pbc_warning,
)

pytest.importorskip("MDAnalysisTests")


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
