"""MDAnalysisBackend.compute_rmsf seam: same translation boundary as
compute_rmsd (selection errors -> UserInputError), plus the Å -> nm
conversion and per-residue aggregation this method adds.
"""

from collections.abc import Callable
from pathlib import Path

import pytest

from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend, _pool_residue_rmsf
from gmx_agent.core.errors import UserInputError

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


def test_pool_residue_rmsf_is_root_mean_square_not_arithmetic_mean() -> None:
    """Two per-atom RMSF values 3 and 4 pool as sqrt((9+16)/2), not 3.5."""
    assert _pool_residue_rmsf([3.0, 4.0]) == pytest.approx(3.5355339059327378)
