"""The default backend: pure-Python, no GROMACS binary required.

This is the default precisely because CI and a clean machine (no GROMACS, no
Ollama, no GPU) must be able to run every analysis. The `gmx` subprocess
backend arrives in ticket 10 as an alternative, not a replacement.
"""

from __future__ import annotations

from pathlib import Path

import MDAnalysis as mda  # noqa: N813 -- "mda" is MDAnalysis's own documented import convention
import numpy as np
from MDAnalysis.analysis import rms
from MDAnalysis.exceptions import SelectionError

from gmx_agent.backends.base import Backend, RmsdBackendResult
from gmx_agent.core.capability import Capability
from gmx_agent.core.errors import UserInputError
from gmx_agent.core.pbc import check_pbc_heuristic, format_pbc_warning
from gmx_agent.core.units import ANGSTROM_PER_NM, angstrom_to_nm, angstrom_to_nm_series


class MDAnalysisBackend(Backend):
    name = "mdanalysis"
    capabilities = frozenset({Capability.RMSD})

    def compute_rmsd(self, topology: Path, trajectory: Path, selection: str) -> RmsdBackendResult:
        universe = mda.Universe(str(topology), str(trajectory))
        # MDAnalysis raises SelectionError for a syntactically or semantically bad
        # selection string; that is user input, not a framework fault. classify()
        # stays free of MDAnalysis-specific knowledge -- the translation happens
        # here, at the one place this module already imports MDAnalysis.
        try:
            analysis = rms.RMSD(universe, select=selection)
            analysis.run()
        except SelectionError as exc:
            raise UserInputError(
                f"Invalid --selection {selection!r}: {exc}. Check the atom selection "
                "syntax (see MDAnalysis's selection-string documentation)."
            ) from exc

        # results.rmsd columns are (frame, time, rmsd); MDAnalysis reports rmsd in
        # angstrom natively, the framework works in nm internally (ticket 09 owns
        # the general-purpose units module, but the conversion must be correct now).
        rmsd_angstrom = analysis.results.rmsd[:, 2]
        rmsd_nm = angstrom_to_nm_series(list(rmsd_angstrom))
        return RmsdBackendResult(rmsd_nm=rmsd_nm)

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
