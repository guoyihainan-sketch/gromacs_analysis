"""The default backend: pure-Python, no GROMACS binary required.

This is the default precisely because CI and a clean machine (no GROMACS, no
Ollama, no GPU) must be able to run every analysis. The `gmx` subprocess
backend arrives in ticket 10 as an alternative, not a replacement.
"""

from __future__ import annotations

import statistics
from pathlib import Path

import MDAnalysis as mda  # noqa: N813 -- "mda" is MDAnalysis's own documented import convention
from MDAnalysis.analysis import rms
from MDAnalysis.exceptions import SelectionError

from gmx_agent.backends.base import Backend, RmsdBackendResult, RmsfBackendResult
from gmx_agent.core.capability import Capability
from gmx_agent.core.errors import UserInputError

ANGSTROM_PER_NM = 10.0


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
    capabilities = frozenset({Capability.RMSD, Capability.RMSF})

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
        rmsd_nm = [value / ANGSTROM_PER_NM for value in rmsd_angstrom]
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
            per_residue.setdefault(int(resid), []).append(float(value_angstrom) / ANGSTROM_PER_NM)
        ordered_resids = sorted(per_residue)
        rmsf_nm = [statistics.fmean(per_residue[resid]) for resid in ordered_resids]
        return RmsfBackendResult(resids=ordered_resids, rmsf_nm=rmsf_nm)
