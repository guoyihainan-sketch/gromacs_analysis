"""GyrateAnalysis seam: parallel declaration, chunk aggregation, and nm export."""

from __future__ import annotations

from pathlib import Path

import MDAnalysis as mda  # noqa: N813 -- "mda" is MDAnalysis's own documented import convention
import numpy as np
import pytest

from gmx_agent.backends.gyrate_analysis import GyrateAnalysis, merge_gyrate_chunk_results
from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend
from gmx_agent.core.errors import UserInputError

pytest.importorskip("MDAnalysisTests")


def test_gyrate_analysis_declares_multiprocessing_backend_support() -> None:
    assert GyrateAnalysis._analysis_algorithm_is_parallelizable is True
    assert "multiprocessing" in GyrateAnalysis.get_supported_backends()


def test_gyrate_analysis_serial_and_chunked_aggregation_match() -> None:
    from MDAnalysis.tests.datafiles import DCD, PSF

    universe = mda.Universe(PSF, DCD)
    atomgroup = universe.select_atoms("protein and name CA")

    full = GyrateAnalysis(atomgroup)
    full.run()

    chunk_results = []
    for start, stop in ((0, 33), (33, 66), (66, None)):
        chunk = GyrateAnalysis(atomgroup)
        chunk.run(start=start, stop=stop)
        chunk_results.append(chunk.results)

    merged_rg, merged_eigenvalues = merge_gyrate_chunk_results(chunk_results)

    assert np.allclose(full.results.rg, merged_rg)
    assert np.allclose(full.results.gyration_eigenvalues, merged_eigenvalues)


def test_compute_gyrate_returns_nm_normalized_lengths() -> None:
    from MDAnalysis.tests.datafiles import DCD, PSF

    backend = MDAnalysisBackend()
    result = backend.compute_gyrate(
        topology=Path(PSF),
        trajectory=Path(DCD),
        selection="protein and name CA",
    )

    assert len(result.gyrate_nm) == 98
    assert len(result.axis1_nm) == 98
    assert len(result.axis2_nm) == 98
    assert len(result.axis3_nm) == 98
    assert max(result.gyrate_nm) < 5.0
    for axis in (result.axis1_nm, result.axis2_nm, result.axis3_nm):
        assert max(axis) < 5.0


def test_compute_gyrate_bad_selection_syntax_is_user_input_error() -> None:
    from MDAnalysis.tests.datafiles import DCD, PSF

    backend = MDAnalysisBackend()

    with pytest.raises(UserInputError, match="--selection"):
        backend.compute_gyrate(
            topology=Path(PSF),
            trajectory=Path(DCD),
            selection="totally not valid @@@ syntax(((",
        )


def test_compute_gyrate_selection_matching_no_atoms_is_user_input_error() -> None:
    from MDAnalysis.tests.datafiles import DCD, PSF

    backend = MDAnalysisBackend()

    with pytest.raises(UserInputError, match="matched no atoms"):
        backend.compute_gyrate(
            topology=Path(PSF),
            trajectory=Path(DCD),
            selection="resname DOESNOTEXIST",
        )
