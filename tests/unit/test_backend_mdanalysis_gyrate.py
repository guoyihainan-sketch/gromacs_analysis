"""GyrateAnalysis seam: parallel declaration, chunk aggregation, and nm export."""

from __future__ import annotations

from pathlib import Path

import MDAnalysis as mda  # noqa: N813 -- "mda" is MDAnalysis's own documented import convention
import numpy as np
import pytest

from gmx_agent.backends.gyrate_analysis import _GYRATE_RESULTS_AGGREGATOR, GyrateAnalysis
from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend
from gmx_agent.core.errors import UserInputError


def test_gyrate_analysis_declares_multiprocessing_backend_support() -> None:
    assert GyrateAnalysis._analysis_algorithm_is_parallelizable is True
    assert "multiprocessing" in GyrateAnalysis.get_supported_backends()


def test_gyrate_analysis_does_not_advertise_dask_backend() -> None:
    assert "dask" not in GyrateAnalysis.get_supported_backends()


def test_gyrate_analysis_serial_and_chunked_aggregation_match() -> None:
    """Unit test for `_GYRATE_RESULTS_AGGREGATOR.merge()` math: manually
    slicing `start`/`stop` and merging the pieces must reproduce a single
    whole-trajectory serial run. This never calls `.run(backend=...)` --
    see `test_gyrate_analysis_serial_and_multiprocessing_backend_match`
    below for the test that actually exercises MDAnalysis's real
    multiprocessing dispatch (ticket 32 item 4: this test's docstring, pre-
    fix, was mistakenly read as covering that too).
    """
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

    merged = _GYRATE_RESULTS_AGGREGATOR.merge(chunk_results)
    merged_rg, merged_eigenvalues = merged.rg, merged.gyration_eigenvalues

    assert np.allclose(full.results.rg, merged_rg)
    assert np.allclose(full.results.gyration_eigenvalues, merged_eigenvalues)


def test_gyrate_analysis_serial_and_multiprocessing_backend_match() -> None:
    """Real backend="multiprocessing" consistency check (ticket 32 item 4).

    Unlike the manual-chunking test above, this drives MDAnalysis's own
    `AnalysisBase.run(backend=...)` dispatch directly -- the same mechanism
    `MDAnalysisBackend.compute_gyrate(frame_parallel=True)` uses in
    production (see `_analysis_run_kwargs()`) -- so a real multiprocessing
    pool actually computes `parallel.results`, not just a hand-spliced
    array pretending to be one.
    """
    from MDAnalysis.tests.datafiles import DCD, PSF

    universe = mda.Universe(PSF, DCD)
    atomgroup = universe.select_atoms("protein and name CA")

    serial = GyrateAnalysis(atomgroup)
    serial.run(backend="serial")

    parallel = GyrateAnalysis(atomgroup)
    parallel.run(backend="multiprocessing")

    assert np.allclose(serial.results.rg, parallel.results.rg)
    assert np.allclose(serial.results.gyration_eigenvalues, parallel.results.gyration_eigenvalues)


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


def _write_zero_mass_ligand_trajectory(tmp_path: Path) -> tuple[Path, Path]:
    from MDAnalysis.coordinates.DCD import DCDWriter
    from MDAnalysis.coordinates.memory import MemoryReader

    n_atoms = 3
    topology = tmp_path / "zero_mass.pdb"
    trajectory = tmp_path / "zero_mass.dcd"
    frame = np.array(
        [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]],
        dtype=np.float32,
    )
    universe = mda.Universe.empty(n_atoms=n_atoms, n_residues=1, atom_resindex=[0] * n_atoms)
    # Names MDAnalysis cannot map to an element, so it guesses mass 0.
    universe.add_TopologyAttr("name", ["LG"] * n_atoms)
    universe.add_TopologyAttr("resname", ["LIG"])
    universe.load_new(frame.reshape(1, n_atoms, 3), format=MemoryReader)
    universe.atoms.write(topology)

    with DCDWriter(str(trajectory), n_atoms) as writer:
        for _ts in universe.trajectory:
            writer.write(universe)
    return topology, trajectory


def test_compute_gyrate_zero_total_mass_is_user_input_error(tmp_path: Path) -> None:
    topology, trajectory = _write_zero_mass_ligand_trajectory(tmp_path)

    with pytest.raises(UserInputError, match="mass"):
        MDAnalysisBackend().compute_gyrate(
            topology=topology,
            trajectory=trajectory,
            selection="all",
        )


def test_compute_gyrate_two_atom_selection_has_finite_axis_components() -> None:
    """A two-atom selection makes the gyration tensor rank-deficient.

    eigvalsh then returns a tiny negative eigenvalue (~1e-16). Taking sqrt
    without clipping produces NaN axis components and a silent NaN mean.
    The smallest principal axis must clip to 0; the others stay finite.
    """
    from MDAnalysis.tests.datafiles import DCD, PSF

    result = MDAnalysisBackend().compute_gyrate(
        topology=Path(PSF),
        trajectory=Path(DCD),
        selection="bynum 1-2",
    )

    for axis in (result.axis1_nm, result.axis2_nm, result.axis3_nm):
        assert np.isfinite(axis).all()
    # Rank-1 tensor: the unused principal axis is numerical zero after clip.
    assert max(result.axis1_nm) == pytest.approx(0.0, abs=1e-8)
    assert all(value > 0.0 for value in result.axis3_nm)
