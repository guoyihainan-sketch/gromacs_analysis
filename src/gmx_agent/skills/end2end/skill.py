"""End-to-end distance skill: per-frame distance between the first and last
atom in an MDAnalysis selection.

Uses MDAnalysis directly inside the skill (no `Backend.compute_*` seam),
following the same pattern as `pca`. Frame-level parallel execution is
unsupported because each frame's distance depends on the full atom positions
at that timestep.
"""

from __future__ import annotations

import MDAnalysis as mda  # noqa: N813
import numpy as np
from MDAnalysis.lib import distances
from pydantic import Field

from gmx_agent.backends.mdanalysis_backend import _select_atoms_or_raise
from gmx_agent.core.artifact import (
    Artifact,
    write_csv_artifact,
    write_figure_artifact,
    write_json_artifact,
)
from gmx_agent.core.input_resolution import resolve_trajectory_input_paths as _resolve_input_paths
from gmx_agent.core.plotting import plot_end2end_timeseries
from gmx_agent.core.skill import Metric, MetricKind, SkillContext, summary_metrics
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
            "MDAnalysis atom selection string; the first and last matched atoms "
            "define the endpoints. Default: 'protein and name CA', matching the "
            "alpha-carbon convention used by the other bundled-demo skills."
        ),
    )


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
    description = "End-to-end distance between first and last selected atom."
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
        first, last = atoms[0], atoms[-1]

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
        artifact = write_json_artifact(
            ctx.run_dir,
            kind="timeseries",
            producer=self.name,
            relative_path=self._artifact_path("end2end_timeseries.json"),
            payload={"distance_nm": distances_nm},
            units="nm",
            meta={"n_frames": n_frames, "selection": params.selection},
        )
        table_artifact = write_csv_artifact(
            ctx.run_dir,
            kind="table",
            producer=self.name,
            relative_path=self._artifact_path("end2end_timeseries.csv"),
            header=["frame_index", "distance_nm"],
            rows=[[index, value] for index, value in enumerate(distances_nm)],
            units="nm",
            meta={"n_frames": n_frames, "selection": params.selection},
        )
        plot_artifact = write_figure_artifact(
            ctx.run_dir,
            kind="plot",
            producer=self.name,
            relative_path=self._artifact_path("end2end_timeseries.png"),
            figure=plot_end2end_timeseries(distances_nm),
            meta={"n_frames": n_frames, "selection": params.selection},
        )
        metrics = {
            **summary_metrics("distance", distances_nm, unit="nm"),
            "n_frames": Metric(float(n_frames), kind=MetricKind.COUNT),
        }
        return [artifact, table_artifact, plot_artifact], metrics, warnings
