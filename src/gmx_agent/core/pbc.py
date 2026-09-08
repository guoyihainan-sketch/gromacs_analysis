"""Heuristic periodic-boundary (PBC) checks for loaded trajectories.

The framework never corrects PBC artifacts itself (non-goal NG-8): it only
detects likely problems and suggests a ``gmx trjconv`` command for the user to
run. Detection is intentionally approximate.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

# Adjacent-frame centre-of-mass displacement above this fraction of the
# shortest box edge triggers a warning. Heuristic only -- not a rigorous test.
COM_JUMP_THRESHOLD_FRACTION = 0.5

# Span of a single molecule above this fraction of the shortest box edge
# triggers a warning: a molecule that wide has almost certainly been split by
# the periodic boundary rather than genuinely stretched. Heuristic only -- not
# a rigorous test. The span must be measured **per molecule**; the span of a
# whole selection is the box itself on any solvated system.
MOLECULE_SPAN_THRESHOLD_FRACTION = 0.9

# Bond records that reach fewer than this fraction of the particles that
# *could* be bonded do not identify molecules and must not be treated as if
# they did: an ordinary .pdb carries CONECT for its ligand only, which
# decomposes a protein into one fragment per atom -- every span zero, every
# trajectory clean, including the broken ones. Measured over connectable
# particles rather than all of them, real topologies score 1.0 and impoverished
# ones under 0.05, so any threshold in between behaves identically; this one
# carries no load and is not tuned.
CONNECTIVITY_COVERAGE_THRESHOLD = 0.5

# The selection meaning "the entire system", for skills that analyse all of it
# and so declare no selection of their own.
WHOLE_SYSTEM_SELECTION = "all"
_WHOLE_SYSTEM_SELECTIONS = frozenset({WHOLE_SYSTEM_SELECTION, "*"})


def is_whole_system_selection(selection: str) -> bool:
    """Whether a selection has a bounding box distinct from the box itself."""
    return selection.strip().lower() in _WHOLE_SYSTEM_SELECTIONS


def format_unidentified_molecules_warning(topology: Path) -> str:
    return (
        "Limited periodic boundary condition (PBC) molecule-span check: "
        f"{topology.name} does not name every connectable atom as part of a "
        "molecule. A whole-system selection has no bounding-box fallback, so a "
        "molecule that is unbonded and also split across more than one residue "
        "can go unseen even when most of the system does identify as molecules "
        "(a protein+water box plus one unbonded ligand still scores ~0.988). "
        "Supply a topology with complete connectivity (.tpr, .psf, or a .pdb "
        "with CONECT records for every molecule), or name a selection other "
        "than the whole system."
    )


def format_pbc_warning(reason: str, topology: Path, trajectory: Path) -> str:
    return (
        "Possible periodic boundary condition (PBC) artifact detected "
        f"({reason}). The trajectory may need molecule wrapping and centering. "
        "Suggested fix: "
        f"gmx trjconv -s {topology.name} -f {trajectory.name} -o fixed.xtc "
        "-pbc mol -center"
    )


def check_pbc_heuristic(
    *,
    com_positions: np.ndarray,
    box_lengths: np.ndarray,
    molecule_spans_nm: np.ndarray | None,
) -> list[str]:
    """Return warning strings for heuristic PBC violations; empty when clean.

    `molecule_spans_nm` is the per-frame span of the widest thing that could
    be measured -- an individual molecule where connectivity names them, the
    whole selection or a single residue otherwise -- or `None` where the
    caller had nothing to measure at all.
    """
    if com_positions.shape[0] < 2:
        return []

    warnings: list[str] = []

    shortest_edges = np.min(box_lengths[:, :3], axis=1)
    com_jumps = np.linalg.norm(np.diff(com_positions, axis=0), axis=1)
    jump_thresholds = COM_JUMP_THRESHOLD_FRACTION * shortest_edges[1:]
    if np.any(com_jumps > jump_thresholds):
        warnings.append(
            "centre-of-mass jump between adjacent frames exceeds half the shortest box edge"
        )

    if molecule_spans_nm is not None and molecule_spans_nm.size > 0:
        span_thresholds = MOLECULE_SPAN_THRESHOLD_FRACTION * shortest_edges
        if np.any(molecule_spans_nm > span_thresholds):
            warnings.append("molecule maximum span approaches the simulation box size")

    return warnings
