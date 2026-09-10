"""The default backend: pure-Python, no GROMACS binary required.

This is the default precisely because CI and a clean machine (no GROMACS, no
Ollama, no GPU) must be able to run every analysis. The `gmx` subprocess
backend is an alternative, not a replacement.
"""

from __future__ import annotations

import math
import os
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import MDAnalysis as mda  # noqa: N813 -- "mda" is MDAnalysis's own documented import convention
import numpy as np
from MDAnalysis.analysis import align, rms
from MDAnalysis.analysis.hydrogenbonds import HydrogenBondAnalysis
from MDAnalysis.exceptions import NoDataError, SelectionError

from gmx_agent.backends.base import (
    Backend,
    GyrateBackendResult,
    HbondBackendResult,
    HbondPairRanking,
    RmsdBackendResult,
    RmsfBackendResult,
)
from gmx_agent.backends.gyrate_analysis import GyrateAnalysis
from gmx_agent.core.capability import Capability
from gmx_agent.core.errors import UserInputError
from gmx_agent.core.pbc import (
    CONNECTIVITY_COVERAGE_THRESHOLD,
    check_pbc_heuristic,
    format_pbc_warning,
    format_unidentified_molecules_warning,
    is_whole_system_selection,
)
from gmx_agent.core.units import (
    ANGSTROM_PER_NM,
    angstrom_to_nm,
    angstrom_to_nm_series,
    nm_to_angstrom,
)


def _pool_residue_rmsf(values: list[float], masses: list[float]) -> float:
    """Mass-weighted RMS of per-atom RMSF values that share a residue.

    RMSF is already a root-mean-square; the matching pool is
    ``sqrt(sum(m v^2) / sum(m))``, the same reduction ``gmx rmsf -res``
    writes. A one-atom-per-residue selection is a no-op.
    """
    total_mass = math.fsum(masses)
    if total_mass <= 0:
        raise UserInputError(
            "total mass of a residue's selected atoms is <= 0; mass-weighted "
            "RMSF is undefined. MDAnalysis assigns mass 0 to atom names it "
            "cannot map to an element."
        )
    return math.sqrt(
        math.fsum(mass * value * value for mass, value in zip(masses, values, strict=True))
        / total_mass
    )


def _sliced_frame_indices(
    n_frames: int, *, start: int | None, stop: int | None, stride: int
) -> list[int]:
    if stride < 1:
        raise UserInputError(f"--stride {stride} must be >= 1.")
    frames = list(range(n_frames))[start:stop:stride]
    if not frames:
        raise UserInputError(
            f"frame range start={start!r} stop={stop!r} stride={stride} "
            f"selected no frames from a trajectory of {n_frames} frame(s)."
        )
    return frames


def _frame_slice_run_kwargs(*, start: int | None, stop: int | None, stride: int) -> dict[str, int]:
    run_kwargs: dict[str, int] = {}
    if start is not None:
        run_kwargs["start"] = start
    if stop is not None:
        run_kwargs["stop"] = stop
    if stride != 1:
        run_kwargs["step"] = stride
    return run_kwargs


def _analysis_run_kwargs(
    *,
    frame_parallel: bool,
    n_workers: int | None,
    start: int | None = None,
    stop: int | None = None,
    stride: int = 1,
) -> dict[str, Any]:
    backend_name = "multiprocessing" if frame_parallel else "serial"
    run_kwargs: dict[str, Any] = {"backend": backend_name}
    if frame_parallel:
        run_kwargs["n_workers"] = n_workers if n_workers is not None else (os.cpu_count() or 1)
    run_kwargs.update(_frame_slice_run_kwargs(start=start, stop=stop, stride=stride))
    return run_kwargs


@contextmanager
def _closing_universe(*args: Any, **kwargs: Any) -> Iterator[mda.Universe]:
    """MDAnalysis Universe has no ``close()``; the reader lives on the trajectory."""
    universe = mda.Universe(*args, **kwargs)
    try:
        yield universe
    finally:
        universe.trajectory.close()


def _select_atoms_or_raise(
    universe: mda.Universe, selection: str, *, min_atoms: int = 1
) -> mda.AtomGroup:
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
    if len(atomgroup) < min_atoms:
        if min_atoms <= 1:
            raise UserInputError(f"--selection {selection!r} matched no atoms in this system.")
        raise UserInputError(
            f"--selection {selection!r} matched fewer than {min_atoms} atoms in this system."
        )
    return atomgroup


def _require_hbond_topology(universe: mda.Universe) -> None:
    """HydrogenBondAnalysis needs charges and bonds; say so before it runs."""
    missing: list[str] = []
    try:
        _ = universe.atoms.charges
    except NoDataError:
        missing.append("charges")
    try:
        _ = universe.atoms.bonds
    except NoDataError:
        missing.append("bonds")
    if missing:
        needed = " and ".join(missing)
        raise UserInputError(
            f"Hydrogen-bond analysis needs topology {needed}. Use a .tpr or "
            ".psf with charges and bonds; .gro/.pdb files do not provide them."
        )


class MDAnalysisBackend(Backend):
    name = "mdanalysis"
    capabilities = frozenset(
        {Capability.RMSD, Capability.RMSF, Capability.HBOND, Capability.GYRATE}
    )

    def compute_rmsd(
        self,
        topology: Path,
        trajectory: Path,
        selection: str,
        *,
        frame_parallel: bool = False,
        n_workers: int | None = None,
        ref_frame: int = 0,
        start: int | None = None,
        stop: int | None = None,
        stride: int = 1,
    ) -> RmsdBackendResult:
        if ref_frame < 0:
            raise UserInputError(f"--ref-frame {ref_frame} must be >= 0.")
        with _closing_universe(str(topology), str(trajectory)) as universe:
            n_frames = universe.trajectory.n_frames
            if ref_frame >= n_frames:
                raise UserInputError(
                    f"--ref-frame {ref_frame} is out of range for a trajectory "
                    f"with {n_frames} frame(s)."
                )
            _sliced_frame_indices(n_frames, start=start, stop=stop, stride=stride)
            # Validates (and raises UserInputError for) the selection string up
            # front; rms.RMSD below re-selects internally using the same string.
            _select_atoms_or_raise(universe, selection)
            # Mass-weighted, because `gmx rms` mass-weights by default (-mw yes)
            # and the two backends must answer the same question. The reference
            # is trajectory frame `ref_frame` here (default 0) and the -s
            # structure on the gmx path.
            analysis = rms.RMSD(universe, select=selection, weights="mass", ref_frame=ref_frame)
            analysis.run(
                **_analysis_run_kwargs(
                    frame_parallel=frame_parallel,
                    n_workers=n_workers,
                    start=start,
                    stop=stop,
                    stride=stride,
                )
            )

            # results.rmsd columns are (frame, time, rmsd); MDAnalysis reports rmsd in
            # angstrom natively; the framework works in nm internally, so convert here.
            rmsd_angstrom = analysis.results.rmsd[:, 2]
            rmsd_nm = angstrom_to_nm_series(list(rmsd_angstrom))
            return RmsdBackendResult(rmsd_nm=rmsd_nm)

    def compute_rmsf(
        self,
        topology: Path,
        trajectory: Path,
        selection: str,
        *,
        frame_parallel: bool = False,
        n_workers: int | None = None,
        start: int | None = None,
        stop: int | None = None,
        stride: int = 1,
    ) -> RmsfBackendResult:
        # rms.RMSF measures fluctuation about the average position in the
        # trajectory's own frame of reference, so an unsuperposed trajectory
        # reports whole-body translation and rotation as per-residue
        # flexibility. MDAnalysis requires the AlignTraj step for exactly this
        # reason; `gmx rmsf -fit` is the same correction on the other backend.
        _ = n_workers
        extra_warnings: list[str] = []
        if frame_parallel:
            extra_warnings.append(
                "MDAnalysis rms.RMSF does not support frame-level parallel execution; "
                "this computation proceeds serially."
            )
        universe = mda.Universe(str(topology), str(trajectory), in_memory=True)
        atomgroup = _select_atoms_or_raise(universe, selection)
        _sliced_frame_indices(universe.trajectory.n_frames, start=start, stop=stop, stride=stride)
        slice_kwargs = _frame_slice_run_kwargs(start=start, stop=stop, stride=stride)
        align.AlignTraj(universe, universe, select=selection, in_memory=True).run(**slice_kwargs)

        analysis = rms.RMSF(atomgroup)
        analysis.run(**slice_kwargs)

        # RMSF is per atom, natively in angstrom. Pool atoms that share a
        # resid with the mass-weighted RMS ``gmx rmsf -res`` uses -- a no-op
        # for a one-atom-per-residue selection like the default "name CA".
        per_residue: dict[int, list[tuple[float, float]]] = {}
        for resid, value_angstrom, mass in zip(
            atomgroup.resids, analysis.results.rmsf, atomgroup.masses, strict=True
        ):
            per_residue.setdefault(int(resid), []).append(
                (angstrom_to_nm(float(value_angstrom)), float(mass))
            )
        ordered_resids = sorted(per_residue)
        rmsf_nm = [
            _pool_residue_rmsf(
                [value for value, _mass in per_residue[resid]],
                [mass for _value, mass in per_residue[resid]],
            )
            for resid in ordered_resids
        ]
        return RmsfBackendResult(
            resids=ordered_resids, rmsf_nm=rmsf_nm, warnings=tuple(extra_warnings)
        )

    def compute_hbonds(
        self,
        topology: Path,
        trajectory: Path,
        *,
        selection: str = "all",
        distance_cutoff_nm: float = 0.3,
        angle_cutoff_deg: float = 150.0,
        top_n_pairs: int = 5,
        frame_parallel: bool = False,
        n_workers: int | None = None,
        start: int | None = None,
        stop: int | None = None,
        stride: int = 1,
    ) -> HbondBackendResult:
        universe = mda.Universe(str(topology), str(trajectory))
        _require_hbond_topology(universe)
        _select_atoms_or_raise(universe, selection)
        n_frames = universe.trajectory.n_frames
        frames = _sliced_frame_indices(n_frames, start=start, stop=stop, stride=stride)

        analysis = HydrogenBondAnalysis(
            universe,
            d_a_cutoff=nm_to_angstrom(distance_cutoff_nm),
            d_h_a_angle_cutoff=angle_cutoff_deg,
        )
        analysis.hydrogens_sel = analysis.guess_hydrogens(selection)
        analysis.acceptors_sel = analysis.guess_acceptors(selection)
        analysis.run(
            **_analysis_run_kwargs(
                frame_parallel=frame_parallel,
                n_workers=n_workers,
                start=start,
                stop=stop,
                stride=stride,
            )
        )

        hbonds = analysis.results.hbonds
        # `row[0]` is MDAnalysis's absolute frame number, not a 0-based index
        # into the sliced output. Emit counts in sliced order so a bond on
        # frame 6 is series position 2 when start=2, stop=8, stride=2.
        # Out-of-range numbers (the frame-999 pin) are ignored.
        counts_by_frame: Counter[int] = Counter()
        pair_counter: Counter[tuple[str, int, str, int]] = Counter()

        for row in hbonds:
            frame = int(row[0])
            donor_idx = int(row[1])
            acceptor_idx = int(row[3])
            counts_by_frame[frame] += 1
            donor_atom = universe.atoms[donor_idx]
            acceptor_atom = universe.atoms[acceptor_idx]
            pair_counter[
                (
                    donor_atom.resname,
                    int(donor_atom.resid),
                    acceptor_atom.resname,
                    int(acceptor_atom.resid),
                )
            ] += 1

        top_pairs = tuple(
            HbondPairRanking(
                donor_resname=donor_resname,
                donor_resid=donor_resid,
                acceptor_resname=acceptor_resname,
                acceptor_resid=acceptor_resid,
                occurrence_count=count,
            )
            for (
                donor_resname,
                donor_resid,
                acceptor_resname,
                acceptor_resid,
            ), count in pair_counter.most_common(top_n_pairs)
        )
        counts = [counts_by_frame.get(frame, 0) for frame in frames]
        return HbondBackendResult(hbond_count=counts, top_pairs=top_pairs)

    def compute_gyrate(
        self,
        topology: Path,
        trajectory: Path,
        selection: str,
        *,
        frame_parallel: bool = False,
        n_workers: int | None = None,
        start: int | None = None,
        stop: int | None = None,
        stride: int = 1,
    ) -> GyrateBackendResult:
        universe = mda.Universe(str(topology), str(trajectory))
        atomgroup = _select_atoms_or_raise(universe, selection)
        _sliced_frame_indices(universe.trajectory.n_frames, start=start, stop=stop, stride=stride)

        analysis = GyrateAnalysis(atomgroup)
        analysis.run(
            **_analysis_run_kwargs(
                frame_parallel=frame_parallel,
                n_workers=n_workers,
                start=start,
                stop=stop,
                stride=stride,
            )
        )

        gyrate_nm = angstrom_to_nm_series(list(analysis.results.rg[:, 0]))
        # eigvalsh can return tiny negatives on rank-deficient tensors
        # (collinear selections); clip so sqrt stays real.
        axis_components_angstrom = np.sqrt(
            np.clip(analysis.results.gyration_eigenvalues, 0.0, None)
        )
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
        # Same translation as compute_rmsd/compute_rmsf/compute_gyrate: an
        # invalid or empty selection is a user error here too, not a silent
        # no-op that would hide the exact problem this check exists to catch.
        atoms = _select_atoms_or_raise(universe, selection)
        return _mdanalysis_pbc_warnings(universe, atoms, topology, trajectory, selection)


def _grouping_plan(indices: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Atom order and `reduceat` offsets that gather equal indices together."""
    order = np.argsort(indices, kind="stable")
    starts = np.flatnonzero(np.diff(indices[order])) + 1
    return order, np.concatenate((np.zeros(1, dtype=np.intp), starts))


@dataclass(frozen=True)
class _ConnectivityCoverage:
    """How many connectable atoms sit in a multi-atom fragment.

    `molecules_identified` is the 0.5 gate that chooses per-molecule vs
    fallback groupings. `complete` is exact integer equality of the same
    counts: a whole-system selection with even one unexplained atom is only
    partly checked, and a float compare against 1.0 would miss that.
    """

    explained: int
    connectable: int

    @property
    def molecules_identified(self) -> bool:
        if not self.connectable:
            return False
        return self.explained >= CONNECTIVITY_COVERAGE_THRESHOLD * self.connectable

    @property
    def complete(self) -> bool:
        return self.connectable > 0 and self.explained == self.connectable


def _connectivity_coverage(universe: mda.Universe, atoms: mda.AtomGroup) -> _ConnectivityCoverage:
    """How much of the topology's bonds say which molecule each atom belongs to.

    Bonds being present is not the same as molecules being identifiable: a
    `.pdb` whose CONECT records cover its ligand only decomposes a protein
    into one fragment per atom, giving every span zero and every trajectory a
    clean bill of health.

    Only particles that *could* have been bonded count towards that judgement.
    A massless virtual site (TIP4P, TIP5P) and the sole atom of its residue (a
    counterion, a coarse-grained solvent bead) are unbonded by construction
    rather than by omission, and counting them measures the water model
    instead of the topology: a real TIP5P box reads as one third unexplained
    and a coarse-grained one as nine tenths, both with flawless connectivity.
    Mass zero alone is not enough to drop an atom -- MDAnalysis guesses 0 for
    any name it cannot map to an element, which is what an unparameterised
    ligand looks like coming back from a `.pdb`. A virtual site always shares
    its residue with mass-bearing atoms; an unguessable bead does not, and
    only the former is excluded.

    Guessing the missing bonds by distance is deliberately not attempted: on a
    molecule split across the periodic boundary the guess confidently returns
    two compact molecules, which is the one answer that makes this check
    report the artifact it exists to find as clean.
    """
    molecule_sizes = np.bincount(universe.atoms.fragindices)[atoms.fragindices]
    residue_sizes = np.bincount(universe.atoms.resindices)[atoms.resindices]
    residue_mass_bearing = np.bincount(
        universe.atoms.resindices, weights=(universe.atoms.masses > 0).astype(np.intp)
    )[atoms.resindices]
    virtual_site = (atoms.masses <= 0) & (residue_mass_bearing > 0)
    connectable = ~virtual_site & (residue_sizes > 1)
    n_connectable = int(np.count_nonzero(connectable))
    explained = int(np.count_nonzero((molecule_sizes > 1) & connectable))
    return _ConnectivityCoverage(explained=explained, connectable=n_connectable)


def _span_groupings(
    universe: mda.Universe, atoms: mda.AtomGroup, selection: str
) -> tuple[list[tuple[np.ndarray | None, np.ndarray]], _ConnectivityCoverage]:
    """Groupings whose widest member the span criterion measures each frame.

    Resolved once for the whole trajectory: neither connectivity nor residue
    membership changes between frames, and MDAnalysis rebuilds the fragment
    tuple on every `.fragments` access.

    Residues are always included and always available -- `.gro` and `.pdb`
    both mandate them. A residue sits inside a molecule, so where connectivity
    is sound its span is already covered by the molecule's and it changes
    nothing; where connectivity leaves a molecule unbonded it is the only
    grouping that still sees it, and it keeps a counterion (one atom, span
    zero) distinct from an unparameterised ligand (one residue, span of the
    box).

    Returns the groupings and the coverage they were chosen from. Coverage
    below the 0.5 threshold picks residue (and named-selection) fallbacks
    instead of molecules; coverage short of every connectable atom, under a
    whole-system selection, is only a partial check and the user has to be
    told -- that is a stricter condition than the grouping gate.
    """
    try:
        coverage = _connectivity_coverage(universe, atoms)
    except NoDataError:
        coverage = _ConnectivityCoverage(explained=0, connectable=0)

    groupings: list[tuple[np.ndarray | None, np.ndarray]] = []
    if coverage.molecules_identified:
        groupings.append(_grouping_plan(atoms.fragindices))
    elif not is_whole_system_selection(selection):
        # A named selection is its own answer when molecules cannot be named:
        # its bounding box is what the criterion measured before molecules
        # were available, and it needs no connectivity. Only the whole system
        # has no such fallback -- its bounding box is the box.
        groupings.append((None, np.zeros(1, dtype=np.intp)))
    groupings.append(_grouping_plan(atoms.resindices))
    return groupings, coverage


def _selection_com_angstrom(atoms: mda.AtomGroup) -> np.ndarray:
    """Mass-weighted centre of mass in Å, matching ``atoms.positions`` units."""
    return np.asarray(atoms.center_of_mass(), dtype=np.float64)


def _max_group_span_angstrom(
    positions: np.ndarray, groupings: list[tuple[np.ndarray | None, np.ndarray]]
) -> float:
    """Widest bounding-box diagonal over every group, an upper bound on the
    true maximum atom-atom distance within one. The exact figure needs an
    N x N distance matrix -- 60 GB per frame at 50k atoms -- for a heuristic
    whose threshold is a round 0.9.
    """
    widest = 0.0
    for order, offsets in groupings:
        grouped = positions if order is None else positions[order]
        extents = np.maximum.reduceat(grouped, offsets, axis=0) - np.minimum.reduceat(
            grouped, offsets, axis=0
        )
        widest = max(widest, float(np.linalg.norm(extents, axis=1).max()))
    return widest


def _mdanalysis_pbc_warnings(
    universe: mda.Universe,
    atoms: mda.AtomGroup,
    topology: Path,
    trajectory: Path,
    selection: str,
) -> list[str]:
    groupings, coverage = _span_groupings(universe, atoms, selection)

    n_frames = universe.trajectory.n_frames
    com_positions = np.empty((n_frames, 3), dtype=np.float64)
    molecule_spans_nm = np.empty(n_frames, dtype=np.float64)
    box_lengths = np.empty((n_frames, 3), dtype=np.float64)
    valid = 0
    skipped = 0

    for _ts in universe.trajectory:
        dimensions = universe.dimensions
        if dimensions is None:
            skipped += 1
            continue
        positions_angstrom = atoms.positions
        com_positions[valid] = _selection_com_angstrom(atoms)
        molecule_spans_nm[valid] = angstrom_to_nm(
            _max_group_span_angstrom(positions_angstrom, groupings)
        )
        box_lengths[valid] = dimensions[:3] / ANGSTROM_PER_NM
        valid += 1

    warnings: list[str] = []
    if skipped:
        remaining = n_frames - skipped
        if remaining == 0:
            warnings.append(
                f"Skipped {skipped} frame(s) without periodic box dimensions; "
                "no frames had a box to check."
            )
            return warnings
        warnings.append(
            f"Skipped {skipped} frame(s) without periodic box dimensions; "
            f"PBC checks ran on the remaining {remaining} frames."
        )

    reasons = check_pbc_heuristic(
        com_positions=com_positions[:valid] / ANGSTROM_PER_NM,
        box_lengths=box_lengths[:valid],
        molecule_spans_nm=molecule_spans_nm[:valid],
    )
    warnings.extend(format_pbc_warning(reason, topology, trajectory) for reason in reasons)
    if not coverage.complete and is_whole_system_selection(selection):
        warnings.append(format_unidentified_molecules_warning(topology))
    return warnings
