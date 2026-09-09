"""End-to-end distance skill: per-frame distance between two selected atoms.

Default `mode=selection_endpoints` uses the first and last atom in MDAnalysis
selection order (the historical demo path). `mode=termini` sorts by segid
then resid and takes those chain ends instead.
"""

from __future__ import annotations

from typing import Literal

import MDAnalysis as mda  # noqa: N813
import numpy as np
from MDAnalysis.lib import distances
from pydantic import Field

from gmx_agent.backends.mdanalysis_backend import _select_atoms_or_raise
from gmx_agent.core.artifact import Artifact
from gmx_agent.core.input_resolution import resolve_trajectory_input_paths as _resolve_input_paths
from gmx_agent.core.plotting import plot_end2end_timeseries
from gmx_agent.core.skill import Metric, SkillContext
from gmx_agent.core.units import angstrom_to_nm
from gmx_agent.skills.base import TrajectorySkill
from gmx_agent.skills.params import TrajectorySelectionParams
from gmx_agent.skills.registry import register

_NO_BOX_WARNING = (
    "end2end distance uses raw Cartesian separation because this trajectory "
    "carries no periodic box dimensions; cross-box atom pairs may be incorrect "
    "until the trajectory is processed with PBC-aware coordinates."
)


class End2EndParams(TrajectorySelectionParams):
    selection: str = Field(
        default="protein and name CA",
        description=(
            "MDAnalysis atom selection string. Together with --mode, this chooses "
            "the two atoms whose distance is measured. Default: 'protein and name CA'."
        ),
    )
    mode: Literal["selection_endpoints", "termini"] = Field(
        default="selection_endpoints",
        description=(
            "How to pick the two endpoints. 'selection_endpoints' (default) uses the "
            "first and last atom in selection order, matching the bundled AdK demo. "
            "'termini' sorts selected atoms by segid then resid and takes the first "
            "and last of that order (true chain ends)."
        ),
    )


def _endpoint_atoms(atoms: mda.AtomGroup, mode: str) -> tuple[mda.Atom, mda.Atom]:
    if mode == "termini":
        order = np.lexsort((atoms.resids, atoms.segids))
        return atoms[int(order[0])], atoms[int(order[-1])]
    return atoms[0], atoms[-1]


def _endpoint_distance_angstrom(
    first_position: np.ndarray, last_position: np.ndarray, dimensions: np.ndarray | None
) -> float:
    if dimensions is None:
        delta = first_position - last_position
        return float(np.linalg.norm(delta))
    return float(
        distances.distance_array(
            first_position.reshape(1, 3),
            last_position.reshape(1, 3),
            box=dimensions,
        )[0, 0]
    )


def _endpoint_distances_angstrom(
    first_positions: np.ndarray,
    last_positions: np.ndarray,
    boxes: list[np.ndarray | None],
) -> np.ndarray:
    """Pairwise first/last distances. One `calc_bonds` when the box is shared.

    `calc_bonds` accepts a single ``[lx, ly, lz, alpha, beta, gamma]`` box.
    A per-frame box array is rejected by MDAnalysis, and using one box for an
    NPT trajectory would change the minimum-image numbers — fall back to the
    per-frame path only when boxes actually differ.
    """
    if first_positions.size == 0:
        return np.asarray([], dtype=float)
    if all(box is None for box in boxes):
        return np.atleast_1d(distances.calc_bonds(first_positions, last_positions))
    first_box = boxes[0]
    if first_box is not None and all(
        box is not None and np.array_equal(box, first_box) for box in boxes
    ):
        return np.atleast_1d(distances.calc_bonds(first_positions, last_positions, box=first_box))
    return np.asarray(
        [
            _endpoint_distance_angstrom(first, last, box)
            for first, last, box in zip(first_positions, last_positions, boxes, strict=True)
        ],
        dtype=float,
    )


@register
class End2EndSkill(TrajectorySkill[End2EndParams]):
    name = "end2end"
    description = (
        "End-to-end distance between two selected atoms (selection-order endpoints "
        "or true chain termini)."
    )
    produces = ("timeseries", "table", "plot")
    Params = End2EndParams
    supports_frame_parallel = False
    frame_parallel_unsupported_reason = (
        "end2end does not support frame-level parallel execution: each frame's "
        "endpoint distance depends on the full atom positions at that timestep, "
        "so this run proceeds serially."
    )
    calls_backend = False

    def _compute(
        self, ctx: SkillContext, params: End2EndParams
    ) -> tuple[list[Artifact], dict[str, Metric], list[str]]:
        topology, trajectory = _resolve_input_paths(params)
        warnings: list[str] = []

        universe = mda.Universe(str(topology), str(trajectory))
        atoms = _select_atoms_or_raise(universe, params.selection, min_atoms=2)
        first, last = _endpoint_atoms(atoms, params.mode)

        no_box_warning_added = False
        first_positions: list[np.ndarray] = []
        last_positions: list[np.ndarray] = []
        boxes: list[np.ndarray | None] = []
        for ts in universe.trajectory:
            if ts.dimensions is None and not no_box_warning_added:
                warnings.append(_NO_BOX_WARNING)
                no_box_warning_added = True
            first_positions.append(np.array(first.position, copy=True))
            last_positions.append(np.array(last.position, copy=True))
            boxes.append(None if ts.dimensions is None else np.array(ts.dimensions, copy=True))
        distances_nm = [
            angstrom_to_nm(float(value))
            for value in _endpoint_distances_angstrom(
                np.asarray(first_positions),
                np.asarray(last_positions),
                boxes,
            )
        ]

        n_frames = len(distances_nm)
        artifacts, metrics = self._emit_timeseries_bundle(
            ctx,
            payload={"distance_nm": distances_nm},
            csv_header=["frame_index", "distance_nm"],
            rows=[[index, value] for index, value in enumerate(distances_nm)],
            plot_fn=lambda: plot_end2end_timeseries(distances_nm),
            metrics_prefix="distance",
            unit="nm",
            json_filename="end2end_timeseries.json",
            json_meta={"n_frames": n_frames, "selection": params.selection, "mode": params.mode},
            csv_meta={"n_frames": n_frames, "selection": params.selection, "mode": params.mode},
            plot_meta={"n_frames": n_frames, "selection": params.selection},
            json_units="nm",
            csv_units="nm",
            series=distances_nm,
            count_name="n_frames",
            count_value=n_frames,
        )
        return artifacts, metrics, warnings
