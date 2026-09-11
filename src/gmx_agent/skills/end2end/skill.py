"""End-to-end distance skill: per-frame distance between two selected atoms.

Default `mode=selection_endpoints` uses the first and last atom in MDAnalysis
selection order (the historical demo path). `mode=termini` sorts by segid
then resid and takes those lexsort ends. On more than one segid that pair is
first-chain N to last-chain C (inter-chain); the skill warns and does not
change the endpoints.
"""

from __future__ import annotations

from typing import Literal

import MDAnalysis as mda  # noqa: N813
import numpy as np
from MDAnalysis.lib import distances
from pydantic import Field

from gmx_agent.backends.mdanalysis_backend import select_atoms_or_raise
from gmx_agent.core.artifact import Artifact
from gmx_agent.core.input_resolution import resolve_trajectory_input_paths as _resolve_input_paths
from gmx_agent.core.plotting import plot_end2end_timeseries
from gmx_agent.core.skill import Metric, MetricKind, SkillContext, summary_metrics
from gmx_agent.core.units import angstrom_to_nm
from gmx_agent.skills.base import TrajectorySkill
from gmx_agent.skills.params import (
    TrajectorySelectionParams,
    selection_field,
    sliced_frame_indices,
)
from gmx_agent.skills.registry import register

_NO_BOX_WARNING = (
    "end2end distance uses raw Cartesian separation because this trajectory "
    "carries no periodic box dimensions; cross-box atom pairs may be incorrect "
    "until the trajectory is processed with PBC-aware coordinates."
)
# Warn when a MIC distance sits at ≥90% of half the shortest box edge, or
# when the raw separation already exceeds that half-box length (wrapped).
_HALF_BOX_WARN_FRACTION = 0.9
_HALF_BOX_WARNING = (
    "end2end distance is near or beyond half the periodic box length; "
    "minimum-image convention may truncate an extended conformation. "
    "Pass --no-minimum-image for raw Cartesian distances."
)
_MULTI_SEGID_TERMINI_WARNING = (
    "mode=termini selected the first-chain N terminus and last-chain C "
    "terminus by (segid, resid) lexsort; the distance is inter-chain, not "
    "a single-chain end-to-end length."
)


class End2EndParams(TrajectorySelectionParams):
    selection: str = selection_field(
        description="Atom selection for the two endpoints. Default: protein CA.",
    )
    mode: Literal["selection_endpoints", "termini"] = Field(
        default="selection_endpoints",
        description="selection_endpoints (index) or termini (segid/resid).",
    )
    minimum_image: bool = Field(
        default=True,
        description="Minimum-image when boxed. Default: True.",
    )


def _endpoint_atoms(atoms: mda.AtomGroup, mode: str) -> tuple[mda.Atom, mda.Atom]:
    if mode == "termini":
        order = np.lexsort((atoms.resids, atoms.segids))
        return atoms[int(order[0])], atoms[int(order[-1])]
    return atoms[0], atoms[-1]


def _endpoint_distance_angstrom(
    first_position: np.ndarray,
    last_position: np.ndarray,
    dimensions: np.ndarray | None,
    *,
    minimum_image: bool = True,
) -> float:
    if dimensions is None or not minimum_image:
        delta = first_position - last_position
        return float(np.linalg.norm(delta))
    return float(
        distances.distance_array(
            first_position.reshape(1, 3),
            last_position.reshape(1, 3),
            box=dimensions,
        )[0, 0]
    )


def _half_box_length_angstrom(dimensions: np.ndarray) -> float:
    return 0.5 * float(min(dimensions[0], dimensions[1], dimensions[2]))


def _needs_half_box_warning(
    raw_angstrom: float, mic_angstrom: float, dimensions: np.ndarray
) -> bool:
    half = _half_box_length_angstrom(dimensions)
    return raw_angstrom > half or mic_angstrom >= _HALF_BOX_WARN_FRACTION * half


def _endpoint_distances_angstrom(
    first_positions: np.ndarray,
    last_positions: np.ndarray,
    boxes: list[np.ndarray | None],
    *,
    minimum_image: bool = True,
) -> np.ndarray:
    """Pairwise first/last distances. One `calc_bonds` when the box is shared.

    `calc_bonds` accepts a single ``[lx, ly, lz, alpha, beta, gamma]`` box.
    A per-frame box array is rejected by MDAnalysis, and using one box for an
    NPT trajectory would change the minimum-image numbers — fall back to the
    per-frame path only when boxes actually differ.
    """
    if first_positions.size == 0:
        return np.asarray([], dtype=float)
    if not minimum_image or all(box is None for box in boxes):
        return np.atleast_1d(distances.calc_bonds(first_positions, last_positions))
    first_box = boxes[0]
    if first_box is not None and all(
        box is not None and np.array_equal(box, first_box) for box in boxes
    ):
        return np.atleast_1d(distances.calc_bonds(first_positions, last_positions, box=first_box))
    return np.asarray(
        [
            _endpoint_distance_angstrom(first, last, box, minimum_image=minimum_image)
            for first, last, box in zip(first_positions, last_positions, boxes, strict=True)
        ],
        dtype=float,
    )


@register
class End2EndSkill(TrajectorySkill[End2EndParams]):
    name = "end2end"
    description = "End-to-end distance between two selected atoms."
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
        atoms = select_atoms_or_raise(universe, params.selection, min_atoms=2)
        first, last = _endpoint_atoms(atoms, params.mode)
        if params.mode == "termini" and len(set(atoms.segids)) > 1:
            warnings.append(_MULTI_SEGID_TERMINI_WARNING)

        no_box_warning_added = False
        first_positions: list[np.ndarray] = []
        last_positions: list[np.ndarray] = []
        boxes: list[np.ndarray | None] = []
        sliced_frame_indices(
            universe.trajectory.n_frames,
            start=params.start,
            stop=params.stop,
            stride=params.stride,
        )
        for ts in universe.trajectory[params.start : params.stop : params.stride]:
            if ts.dimensions is None and not no_box_warning_added:
                warnings.append(_NO_BOX_WARNING)
                no_box_warning_added = True
            first_positions.append(np.array(first.position, copy=True))
            last_positions.append(np.array(last.position, copy=True))
            boxes.append(None if ts.dimensions is None else np.array(ts.dimensions, copy=True))
        first_xyz = np.asarray(first_positions)
        last_xyz = np.asarray(last_positions)
        used_angstrom = _endpoint_distances_angstrom(
            first_xyz,
            last_xyz,
            boxes,
            minimum_image=params.minimum_image,
        )
        if params.minimum_image and any(box is not None for box in boxes):
            raw_angstrom = _endpoint_distances_angstrom(
                first_xyz, last_xyz, boxes, minimum_image=False
            )
            for raw, mic, box in zip(raw_angstrom, used_angstrom, boxes, strict=True):
                if box is not None and _needs_half_box_warning(float(raw), float(mic), box):
                    warnings.append(_HALF_BOX_WARNING)
                    break
        distances_nm = [angstrom_to_nm(float(value)) for value in used_angstrom]

        n_frames = len(distances_nm)
        metrics = summary_metrics("distance", distances_nm, unit="nm")
        metrics["n_frames"] = Metric(float(n_frames), kind=MetricKind.COUNT)
        figure = plot_end2end_timeseries(distances_nm)
        artifacts = [
            self.emit_json(
                ctx,
                payload={"distance_nm": distances_nm},
                filename="end2end_timeseries.json",
                units="nm",
                meta={"n_frames": n_frames, "selection": params.selection, "mode": params.mode},
            ),
            self.emit_table(
                ctx,
                header=["frame_index", "distance_nm"],
                rows=[[index, value] for index, value in enumerate(distances_nm)],
                filename="end2end_timeseries.csv",
                units="nm",
                meta={"n_frames": n_frames, "selection": params.selection, "mode": params.mode},
            ),
            self.emit_plot(
                ctx,
                figure=figure,
                filename="end2end_timeseries.png",
                meta={"n_frames": n_frames, "selection": params.selection},
            ),
        ]
        return artifacts, metrics, warnings
