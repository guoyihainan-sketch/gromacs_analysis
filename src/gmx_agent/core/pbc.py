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

# Maximum atom-atom span above this fraction of the shortest box edge triggers
# a warning. Heuristic only -- not a rigorous test.
MOLECULE_SPAN_THRESHOLD_FRACTION = 0.9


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
    """Return warning strings for heuristic PBC violations; empty when clean."""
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
