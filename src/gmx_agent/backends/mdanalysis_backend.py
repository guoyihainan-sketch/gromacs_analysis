"""The default backend: pure-Python, no GROMACS binary required.

This is the default precisely because CI and a clean machine (no GROMACS, no
Ollama, no GPU) must be able to run every analysis. The `gmx` subprocess
backend arrives in ticket 10 as an alternative, not a replacement.
"""

from __future__ import annotations

import statistics
from pathlib import Path

import MDAnalysis as mda  # noqa: N813 -- "mda" is MDAnalysis's own documented import convention
import numpy as np
from MDAnalysis.analysis import rms
from MDAnalysis.exceptions import SelectionError

from gmx_agent.backends.base import (
    Backend,
    GyrateBackendResult,
    RmsdBackendResult,
    RmsfBackendResult,
)
from gmx_agent.backends.gyrate_analysis import GyrateAnalysis
from gmx_agent.core.capability import Capability
from gmx_agent.core.errors import UserInputError
from gmx_agent.core.pbc import check_pbc_heuristic, format_pbc_warning
from gmx_agent.core.units import ANGSTROM_PER_NM, angstrom_to_nm, angstrom_to_nm_series


def _select_atoms_or_raise(universe: mda.Universe, selection: str) -> mda.AtomGroup:
    # MDAnalysis raises SelectionError for a syntactically or semantically bad
    # selection string; that is user input, not a framework fault. classify()
    # stays free of MDAnalysis-specific knowledge -- the translation happens
    # here, at the one place this module already imports MDAnalysis.
    try:
        atomgroup = universe.select_atoms(selection)
    except SelectionError as exc:
        raise UserInputError(
            f"Invalid --selection {selection!r}: {exc}. Check the atom selection "
            "syntax (see MDAnalysis's selection-string documentation)."
        ) from exc
    if len(atomgroup) == 0:
        raise UserInputError(f"--selection {selection!r} matched no atoms in this system.")
    return atomgroup


class MDAnalysisBackend(Backend):
    name = "mdanalysis"
    capabilities = frozenset({Capability.RMSD, Capability.RMSF, Capability.GYRATE})

    def compute_rmsd(self, topology: Path, trajectory: Path, selection: str) -> RmsdBackendResult:
        universe = mda.Universe(str(topology), str(trajectory))
        # Validates (and raises UserInputError for) the selection string up
        # front; rms.RMSD below re-selects internally using the same string.
        _select_atoms_or_raise(universe, selection)
        analysis = rms.RMSD(universe, select=selection)
        analysis.run()

        # results.rmsd columns are (frame, time, rmsd); MDAnalysis reports rmsd in
        # angstrom natively, the framework works in nm internally (ticket 09 owns
        # the general-purpose units module, but the conversion must be correct now).
        rmsd_angstrom = analysis.results.rmsd[:, 2]
        rmsd_nm = angstrom_to_nm_series(list(rmsd_angstrom))
        return RmsdBackendResult(rmsd_nm=rmsd_nm)

    def compute_rmsf(self, topology: Path, trajectory: Path, selection: str) -> RmsfBackendResult:
        universe = mda.Universe(str(topology), str(trajectory))
        atomgroup = _select_atoms_or_raise(universe, selection)

        analysis = rms.RMSF(atomgroup)
        analysis.run()

        # RMSF is per atom, natively in angstrom. Aggregate to per-residue (in
        # nm) by averaging atoms that share a resid -- a no-op for a
        # one-atom-per-residue selection like the default "name CA", but
        # correct for a selection with several atoms per residue too.
        per_residue: dict[int, list[float]] = {}
        for resid, value_angstrom in zip(atomgroup.resids, analysis.results.rmsf, strict=True):
            per_residue.setdefault(int(resid), []).append(angstrom_to_nm(float(value_angstrom)))
        ordered_resids = sorted(per_residue)
        rmsf_nm = [statistics.fmean(per_residue[resid]) for resid in ordered_resids]
        return RmsfBackendResult(resids=ordered_resids, rmsf_nm=rmsf_nm)

    def compute_gyrate(
        self, topology: Path, trajectory: Path, selection: str
    ) -> GyrateBackendResult:
        universe = mda.Universe(str(topology), str(trajectory))
        atomgroup = _select_atoms_or_raise(universe, selection)

        analysis = GyrateAnalysis(atomgroup)
        analysis.run()

        gyrate_nm = angstrom_to_nm_series(list(analysis.results.rg[:, 0]))
        axis_components_angstrom = np.sqrt(analysis.results.gyration_eigenvalues)
        axis1_nm = angstrom_to_nm_series(list(axis_components_angstrom[:, 0]))
        axis2_nm = angstrom_to_nm_series(list(axis_components_angstrom[:, 1]))
        axis3_nm = angstrom_to_nm_series(list(axis_components_angstrom[:, 2]))
        return GyrateBackendResult(
            gyrate_nm=gyrate_nm,
            axis1_nm=axis1_nm,
            axis2_nm=axis2_nm,
            axis3_nm=axis3_nm,
        )

    def check_pbc(self, topology: Path, trajectory: Path, selection: str = "all") -> list[str]:
        universe = mda.Universe(str(topology), str(trajectory))
        return _mdanalysis_pbc_warnings(universe, topology, trajectory, selection)


def _mdanalysis_pbc_warnings(
    universe: mda.Universe, topology: Path, trajectory: Path, selection: str
) -> list[str]:
    atoms = universe.select_atoms(selection)
    if len(atoms) == 0:
        return []

    com_positions = np.empty((universe.trajectory.n_frames, 3), dtype=np.float64)
    molecule_spans_nm = np.empty(universe.trajectory.n_frames, dtype=np.float64)
    box_lengths = np.empty((universe.trajectory.n_frames, 3), dtype=np.float64)

    for frame_index, _ts in enumerate(universe.trajectory):
        positions_angstrom = atoms.positions
        com_positions[frame_index] = positions_angstrom.mean(axis=0)
        if len(positions_angstrom) > 1:
            diffs = positions_angstrom[:, None, :] - positions_angstrom[None, :, :]
            molecule_spans_nm[frame_index] = angstrom_to_nm(
                float(np.linalg.norm(diffs, axis=-1).max())
            )
        else:
            molecule_spans_nm[frame_index] = 0.0

        dimensions = universe.dimensions
        if dimensions is None:
            return []
        box_lengths[frame_index] = dimensions[:3] / ANGSTROM_PER_NM

    reasons = check_pbc_heuristic(
        com_positions=com_positions / ANGSTROM_PER_NM,
        box_lengths=box_lengths,
        molecule_spans_nm=molecule_spans_nm,
    )
    return [format_pbc_warning(reason, topology, trajectory) for reason in reasons]
