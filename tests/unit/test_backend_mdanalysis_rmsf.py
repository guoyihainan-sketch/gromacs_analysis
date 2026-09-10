"""MDAnalysisBackend.compute_rmsf seam: same translation boundary as
compute_rmsd (selection errors -> UserInputError), plus the Å -> nm
conversion and per-residue aggregation this method adds.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from pathlib import Path

import MDAnalysis as mda  # noqa: N813
import numpy as np
import pytest
from MDAnalysis.analysis import align, rms

from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend
from gmx_agent.core.errors import UserInputError
from gmx_agent.core.units import angstrom_to_nm

# A rigid body's atoms do not fluctuate relative to the structure at all;
# only single-precision storage and the superposition solver separate the
# answer from exactly zero.
RIGID_RMSF_TOLERANCE_NM = 1e-4


def test_compute_rmsf_returns_one_value_per_residue_in_nm_range() -> None:
    from MDAnalysis.tests.datafiles import DCD, PSF

    backend = MDAnalysisBackend()

    result = backend.compute_rmsf(
        topology=Path(PSF), trajectory=Path(DCD), selection="protein and name CA"
    )

    assert len(result.resids) == len(result.rmsf_nm)
    assert result.resids == sorted(result.resids)
    assert result.resids == sorted(set(result.resids))  # no duplicate resids
    # MDAnalysis reports RMSF in angstrom; a correctly-converted nm value for
    # this system's CA fluctuations is well under 5 nm (an un-converted
    # angstrom value would be ~10x larger).
    assert all(0.0 <= value < 5.0 for value in result.rmsf_nm)


def test_rigid_rotation_has_no_per_residue_fluctuation(
    rigid_rotation_system: Callable[..., tuple[Path, Path]],
) -> None:
    """Rotating a rigid body changes no interatomic distance, so every
    residue's fluctuation about the superposed structure must be zero.
    """
    topology, trajectory = rigid_rotation_system()

    result = MDAnalysisBackend().compute_rmsf(
        topology=topology, trajectory=trajectory, selection="protein and name CA"
    )

    assert max(result.rmsf_nm) == pytest.approx(0.0, abs=RIGID_RMSF_TOLERANCE_NM)


def test_compute_rmsf_bad_selection_syntax_is_reported_as_actionable_user_input_error() -> None:
    from MDAnalysis.tests.datafiles import DCD, PSF

    backend = MDAnalysisBackend()

    with pytest.raises(UserInputError, match="--selection"):
        backend.compute_rmsf(
            topology=Path(PSF),
            trajectory=Path(DCD),
            selection="totally not valid @@@ syntax(((",
        )


def test_compute_rmsf_selection_matching_no_atoms_is_actionable_user_input_error() -> None:
    from MDAnalysis.tests.datafiles import DCD, PSF

    backend = MDAnalysisBackend()

    with pytest.raises(UserInputError, match="matched no atoms"):
        backend.compute_rmsf(
            topology=Path(PSF), trajectory=Path(DCD), selection="resname DOES_NOT_EXIST"
        )


# Residue 1 is sulfur + hydrogen (masses ~32 vs ~1 after PDB reload). Three
# distant carbons stay put so AlignTraj on ``all`` is nearly the identity and
# the two residue-1 atoms can keep unequal RMSF — a two-atom-only selection
# would split a bond stretch equally and hide the weighting difference.
# Hydrogen y-coordinates (Å): 0, 2, -2, 1. Sulfur never moves.
_PINNED_REFERENCE_ANGSTROM = np.array(
    [
        [0.0, 0.0, 0.0],
        [2.0, 0.0, 0.0],
        [0.0, 8.0, 0.0],
        [8.0, 0.0, 0.0],
        [0.0, 0.0, 8.0],
    ],
    dtype=np.float32,
)
_HYDROGEN_Y_ANGSTROM = (0.0, 2.0, -2.0, 1.0)
_BOX_EDGE_ANGSTROM = 40.0


def _unequal_mass_two_atom_residue(directory: Path) -> tuple[Path, Path]:
    universe = mda.Universe.empty(
        n_atoms=5,
        n_residues=4,
        atom_resindex=np.array([0, 0, 1, 2, 3]),
        trajectory=True,
    )
    universe.add_TopologyAttr("name", ["SD", "HA", "CA", "CA", "CA"])
    universe.add_TopologyAttr("type", ["S", "H", "C", "C", "C"])
    universe.add_TopologyAttr("element", ["S", "H", "C", "C", "C"])
    universe.add_TopologyAttr("resname", ["CYS", "ALA", "ALA", "ALA"])
    universe.add_TopologyAttr("resid", [1, 2, 3, 4])
    universe.add_TopologyAttr("segid", ["A"])
    box = [_BOX_EDGE_ANGSTROM] * 3 + [90.0] * 3
    topology = directory / "unequal_mass_rmsf.pdb"
    trajectory = directory / "unequal_mass_rmsf.dcd"
    with mda.Writer(str(trajectory), n_atoms=5) as writer:
        for hydrogen_y in _HYDROGEN_Y_ANGSTROM:
            positions = _PINNED_REFERENCE_ANGSTROM.copy()
            positions[1, 1] = hydrogen_y
            universe.atoms.positions = positions
            universe.dimensions = box
            writer.write(universe.atoms)
    universe.atoms.positions = _PINNED_REFERENCE_ANGSTROM
    universe.dimensions = box
    universe.atoms.write(str(topology))
    return topology, trajectory


def _independent_residue_pool(
    topology: Path, trajectory: Path, *, resid: int
) -> tuple[float, float]:
    """Mass-weighted vs unweighted RMS of per-atom RMSF (nm) for one residue.

    Per-atom RMSF comes from MDAnalysis ``rms.RMSF`` after the same
    ``AlignTraj`` the backend runs. The pool itself is the published
    ``gmx rmsf -res`` formula, not ``_pool_residue_rmsf``.
    """
    universe = mda.Universe(str(topology), str(trajectory), in_memory=True)
    atomgroup = universe.select_atoms("all")
    align.AlignTraj(universe, universe, select="all", in_memory=True).run()
    analysis = rms.RMSF(atomgroup)
    analysis.run()
    values_nm: list[float] = []
    masses: list[float] = []
    for atom_resid, value_angstrom, mass in zip(
        atomgroup.resids, analysis.results.rmsf, atomgroup.masses, strict=True
    ):
        if int(atom_resid) != resid:
            continue
        values_nm.append(angstrom_to_nm(float(value_angstrom)))
        masses.append(float(mass))
    assert len(values_nm) == 2
    assert abs(values_nm[0] - values_nm[1]) > 1e-3
    assert abs(masses[0] - masses[1]) > 1.0
    total_mass = math.fsum(masses)
    mass_weighted = math.sqrt(
        math.fsum(mass * value * value for mass, value in zip(masses, values_nm, strict=True))
        / total_mass
    )
    unweighted = math.sqrt(math.fsum(value * value for value in values_nm) / len(values_nm))
    assert abs(mass_weighted - unweighted) > 1e-4
    return mass_weighted, unweighted


def test_compute_rmsf_pools_multi_atom_residue_mass_weighted(tmp_path: Path) -> None:
    """gmx rmsf -res pools as sqrt(sum(m v^2) / sum(m)), not sqrt(mean(v^2))."""
    topology, trajectory = _unequal_mass_two_atom_residue(tmp_path)
    expected_nm, unweighted_nm = _independent_residue_pool(topology, trajectory, resid=1)

    result = MDAnalysisBackend().compute_rmsf(
        topology=topology, trajectory=trajectory, selection="all"
    )

    residue_one = result.rmsf_nm[result.resids.index(1)]
    assert residue_one == pytest.approx(expected_nm, abs=1e-9)
    assert residue_one != pytest.approx(unweighted_nm, abs=1e-4)
