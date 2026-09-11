"""PCA skill: principal component analysis with variance fractions and
trajectory projections on the first two components.

Uses MDAnalysis's `PCA` analysis class directly (no `Backend.compute_pca`
seam): PCA needs trajectory-wide covariance statistics that do not map
cleanly onto the per-frame backend methods used by RMSD/RMSF, and this
skill does not require a second backend implementation path.

By default the trajectory is least-squares superposed onto its first frame
(`--no-align` opts out) before the covariance matrix is accumulated, matching
`gmx covar`, which fits by default. Without that step the covariance is
dominated by whole-body translation and rotation and the reported components
describe rigid-body drift rather than internal motion -- and the `fel` skill,
which consumes the projection artifact, inherits the same error.

The superposition is applied to the in-memory coordinates rather than through
`PCA(align=True)`: `PCA.transform` re-reads the trajectory and does not align,
so the fit and the projection would otherwise disagree about which frames they
describe.

Frame-level parallel execution is explicitly unsupported: the covariance
matrix depends on the mean structure over the entire trajectory.
"""

from __future__ import annotations

import MDAnalysis as mda  # noqa: N813
from MDAnalysis.analysis.align import AlignTraj
from MDAnalysis.analysis.pca import PCA
from pydantic import Field

from gmx_agent.backends.mdanalysis_backend import select_atoms_or_raise
from gmx_agent.core.artifact import Artifact
from gmx_agent.core.errors import UserInputError
from gmx_agent.core.input_resolution import resolve_trajectory_input_paths as _resolve_input_paths
from gmx_agent.core.plotting import plot_pca_scree_and_projection
from gmx_agent.core.skill import Metric, MetricKind, SkillContext
from gmx_agent.core.units import angstrom_to_nm_series
from gmx_agent.skills.base import TrajectorySkill
from gmx_agent.skills.params import TrajectorySelectionParams, sliced_frame_indices
from gmx_agent.skills.registry import register

_PROJECTION_COMPONENTS = 2


class PcaParams(TrajectorySelectionParams):
    n_components: int = Field(
        default=10,
        ge=1,
        description="Principal components to fit. Default: 10.",
    )
    align: bool = Field(
        default=True,
        description="Fit onto the first frame before PCA. Default: True.",
    )


def _variance_fractions(cumulated_variance: list[float]) -> list[float]:
    """Per-component share of the full-spectrum variance, derived from
    `cumulated_variance` (MDAnalysis's own full-spectrum-normalized figure)
    by differencing consecutive cumulative values. Deliberately not
    `raw_variance[i] / raw_variance[:n_components].sum()`: that renormalizes
    to the *retained* subset, so shrinking `n_components` inflates every
    fraction (100% at n_components=1) even though a component's true
    contribution to the full spectrum cannot depend on how many components
    were kept.
    """
    fractions = []
    previous = 0.0
    for value in cumulated_variance:
        fractions.append(value - previous)
        previous = value
    return fractions


@register
class PcaSkill(TrajectorySkill[PcaParams]):
    name = "pca"
    description = (
        "Principal component analysis with variance contribution fractions and "
        "trajectory projections on the first two components."
    )
    produces = ("pca_variance", "pca_projection", "table", "plot")
    Params = PcaParams
    supports_frame_parallel = False
    frame_parallel_unsupported_reason = (
        "pca does not support frame-level parallel execution: the covariance matrix "
        "requires the mean structure over the full trajectory, so this run proceeds "
        "serially."
    )
    # See `Skill.calls_backend`: this skill calls MDAnalysis's `PCA` class
    # directly (module docstring), never `ctx.backend.compute_*`, so its
    # `SkillResult.backend_used` reports only the run's configured default
    # backend, not a backend this skill actually delegated computation to.
    calls_backend = False

    def _compute(
        self, ctx: SkillContext, params: PcaParams
    ) -> tuple[list[Artifact], dict[str, Metric], list[str]]:
        topology, trajectory = _resolve_input_paths(params)

        universe = mda.Universe(str(topology), str(trajectory), in_memory=params.align)
        frames = sliced_frame_indices(
            universe.trajectory.n_frames,
            start=params.start,
            stop=params.stop,
            stride=params.stride,
        )
        if len(frames) < 2:
            raise UserInputError(
                "PCA needs at least two trajectory frames to form a covariance "
                "matrix; this frame range has "
                f"{len(frames)} frame(s)."
            )
        atomgroup = select_atoms_or_raise(universe, params.selection)
        slice_kwargs: dict[str, int] = {}
        if params.start is not None:
            slice_kwargs["start"] = params.start
        if params.stop is not None:
            slice_kwargs["stop"] = params.stop
        if params.stride != 1:
            slice_kwargs["step"] = params.stride
        if params.align:
            AlignTraj(universe, universe, select=params.selection, in_memory=True).run(
                **slice_kwargs
            )

        analysis = PCA(universe, select=params.selection, n_components=params.n_components)
        analysis.run(**slice_kwargs)

        cumulated_variance = [float(value) for value in analysis.results.cumulated_variance]
        variance_fraction = _variance_fractions(cumulated_variance)
        n_components = len(variance_fraction)
        n_frames = len(frames)

        n_projection_components = min(_PROJECTION_COMPONENTS, n_components)
        projection_angstrom = analysis.transform(
            atomgroup, n_components=n_projection_components, **slice_kwargs
        )
        projection_nm = [
            angstrom_to_nm_series([float(row[component]) for row in projection_angstrom])
            for component in range(n_projection_components)
        ]

        table_header = ["frame_index", "pc1_nm"]
        table_rows = [[index, projection_nm[0][index]] for index in range(n_frames)]
        if n_projection_components > 1:
            table_header.append("pc2_nm")
            table_rows = [
                [index, projection_nm[0][index], projection_nm[1][index]]
                for index in range(n_frames)
            ]
        pc2_for_plot = projection_nm[1] if n_projection_components > 1 else projection_nm[0]
        metrics: dict[str, Metric] = {
            "n_components": Metric(float(n_components), kind=MetricKind.COUNT),
            "n_frames": Metric(float(n_frames), kind=MetricKind.COUNT),
        }
        for index, (fraction, cumulative) in enumerate(
            zip(variance_fraction, cumulated_variance, strict=True),
            start=1,
        ):
            metrics[f"pc{index}_variance_fraction"] = Metric(fraction, unit="")
            metrics[f"pc{index}_cumulated_variance"] = Metric(cumulative, unit="")
        figure = plot_pca_scree_and_projection(
            variance_fraction,
            projection_nm[0],
            pc2_for_plot,
        )
        artifacts = [
            self.emit_json(
                ctx,
                payload={
                    "component_index": list(range(1, n_components + 1)),
                    "variance_fraction": variance_fraction,
                    "cumulated_variance": cumulated_variance,
                },
                filename="pca_variance.json",
                kind="pca_variance",
                meta={
                    "n_components": n_components,
                    "selection": params.selection,
                    "n_frames": n_frames,
                },
            ),
            self.emit_json(
                ctx,
                payload={
                    "frame_index": frames,
                    "projection_nm": {
                        f"pc{index + 1}": projection_nm[index]
                        for index in range(n_projection_components)
                    },
                },
                filename="pca_projection.json",
                kind="pca_projection",
                units="nm",
                meta={
                    "n_projection_components": n_projection_components,
                    "selection": params.selection,
                    "n_frames": n_frames,
                },
            ),
            self.emit_table(
                ctx,
                header=table_header,
                rows=table_rows,
                filename="pca_projection.csv",
                units="nm",
                meta={"n_frames": n_frames, "selection": params.selection},
            ),
            self.emit_plot(
                ctx,
                figure=figure,
                filename="pca_plot.png",
                meta={"n_components": n_components, "n_frames": n_frames},
            ),
        ]
        return artifacts, metrics, []
