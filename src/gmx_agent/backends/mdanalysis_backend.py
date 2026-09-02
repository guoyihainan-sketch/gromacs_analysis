"""The default backend: pure-Python, no GROMACS binary required.

This is the default precisely because CI and a clean machine (no GROMACS, no
Ollama, no GPU) must be able to run every analysis. The `gmx` subprocess
backend arrives in ticket 10 as an alternative, not a replacement.
"""

from __future__ import annotations

from pathlib import Path

import MDAnalysis as mda  # noqa: N813 -- "mda" is MDAnalysis's own documented import convention
from MDAnalysis.analysis import rms
from MDAnalysis.exceptions import SelectionError

from gmx_agent.backends.base import Backend, RmsdBackendResult
from gmx_agent.core.capability import Capability
from gmx_agent.core.errors import UserInputError

ANGSTROM_PER_NM = 10.0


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
        rmsd_nm = [value / ANGSTROM_PER_NM for value in rmsd_angstrom]
        return RmsdBackendResult(rmsd_nm=rmsd_nm)
