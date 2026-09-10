"""RMSD parity: both backends report the *mass-weighted* deviation.

`gmx rms` mass-weights by default (`-mw yes`). Rather than switch GROMACS off
its own convention, the MDAnalysis path was switched on to match, so the two
backends answer the same question for the same inputs.

The reference still differs and cannot be reconciled from here: the
MDAnalysis path fits against trajectory frame ``ref_frame`` (default 0),
`gmx rms` against whatever structure `-s` names. See ARCHITECTURE.md section 7.
"""

from __future__ import annotations

from pathlib import Path

import MDAnalysis as mda  # noqa: N813
import numpy as np
import pytest

from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend

# Two sulfurs at (+/-1, 0, 0) and two hydrogens at (0, +/-10, 0); the second
# frame is that same shape scaled by 1.1 about the origin. Uniform scaling is
# orthogonal to rigid-body motion, so the optimal superposition is the
# identity and the RMSD is exactly (scale - 1) * radius of gyration:
#
#   mass-weighted: 0.1 * sqrt((2*32.06*1 + 2*1.008*100) / (2*32.06 + 2*1.008))
#                = 0.1 * sqrt(265.72 / 66.136) = 0.200444 A = 0.0200444 nm
#   unweighted:    0.1 * sqrt((2*1 + 2*100) / 4) = 0.710634 A = 0.0710634 nm
HEAVY_OFFSET_ANGSTROM = 1.0
LIGHT_OFFSET_ANGSTROM = 10.0
BREATHING_SCALE = 1.1
MASS_WEIGHTED_RMSD_NM = 0.0200444
UNWEIGHTED_RMSD_NM = 0.0710634
BOX_EDGE_ANGSTROM = 60.0


@pytest.fixture
def breathing_system(tmp_path: Path) -> tuple[Path, Path]:
    reference = np.array(
        [
            [HEAVY_OFFSET_ANGSTROM, 0.0, 0.0],
            [-HEAVY_OFFSET_ANGSTROM, 0.0, 0.0],
            [0.0, LIGHT_OFFSET_ANGSTROM, 0.0],
            [0.0, -LIGHT_OFFSET_ANGSTROM, 0.0],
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
    box = [BOX_EDGE_ANGSTROM] * 3 + [90.0] * 3
    universe.atoms.positions = reference
    universe.dimensions = box

    topology = tmp_path / "breathing.pdb"
    universe.atoms.write(str(topology))

    trajectory = tmp_path / "breathing.dcd"
    with mda.Writer(str(trajectory), n_atoms=4) as writer:
        for positions in (reference, reference * BREATHING_SCALE):
            universe.atoms.positions = positions
            universe.dimensions = box
            writer.write(universe.atoms)
    return topology, trajectory


def test_compute_rmsd_is_mass_weighted(breathing_system: tuple[Path, Path]) -> None:
    topology, trajectory = breathing_system

    result = MDAnalysisBackend().compute_rmsd(
        topology=topology, trajectory=trajectory, selection="all"
    )

    assert result.rmsd_nm[0] == pytest.approx(0.0, abs=1e-6)
    assert result.rmsd_nm[1] == pytest.approx(MASS_WEIGHTED_RMSD_NM, abs=1e-6)
    # The fixture is only informative because the two conventions disagree.
    assert abs(MASS_WEIGHTED_RMSD_NM - UNWEIGHTED_RMSD_NM) > 1e-3


def test_compute_rmsd_ref_frame_one_is_not_frame_zero_reference(
    breathing_system: tuple[Path, Path],
) -> None:
    """A non-zero reference must change the series.

    A pure rigid translation is removed by the existing least-squares fit, so
    both frames would report ~0 nm against either reference. This fixture
    instead uniformly scales the same four atoms (orthogonal to rigid-body
    motion). The mass-weighted RMSD of that scale is the hand-worked
    ``MASS_WEIGHTED_RMSD_NM`` above; swapping the reference frame swaps which
    row is zero.
    """
    topology, trajectory = breathing_system
    backend = MDAnalysisBackend()

    against_frame_zero = backend.compute_rmsd(
        topology=topology, trajectory=trajectory, selection="all"
    )
    against_frame_one = backend.compute_rmsd(
        topology=topology, trajectory=trajectory, selection="all", ref_frame=1
    )

    assert against_frame_zero.rmsd_nm != pytest.approx(against_frame_one.rmsd_nm)
    assert against_frame_one.rmsd_nm[1] == pytest.approx(0.0, abs=1e-6)
    assert against_frame_one.rmsd_nm[0] == pytest.approx(MASS_WEIGHTED_RMSD_NM, abs=1e-6)
