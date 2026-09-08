"""PCA skill: principal component analysis with variance fractions and
trajectory projections on the first two components.

Uses MDAnalysis's `PCA` analysis class directly (no `Backend.compute_pca`
seam): PCA needs trajectory-wide covariance statistics that do not map
cleanly onto the per-frame backend methods used by RMSD/RMSF, and ticket
14 does not require a second backend implementation path.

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

import time
from pathlib import Path

import MDAnalysis as mda  # noqa: N813
from MDAnalysis.analysis.align import AlignTraj
from MDAnalysis.analysis.pca import PCA
from pydantic import Field

from gmx_agent.backends.mdanalysis_backend import _select_atoms_or_raise
from gmx_agent.core.artifact import (
    InputFile,
    write_csv_artifact,
    write_figure_artifact,
    write_json_artifact,
)
from gmx_agent.core.input_resolution import resolve_trajectory_input_paths as _resolve_input_paths
from gmx_agent.core.plotting import plot_pca_scree_and_projection
from gmx_agent.core.skill import (
    Metric,
    MetricKind,
    PbcCheckInputs,
    Skill,
    SkillContext,
    SkillResult,
    SkillStatus,
)
from gmx_agent.core.units import angstrom_to_nm_series
from gmx_agent.skills.params import (
    TrajectorySelectionParams,
    describe_trajectory_inputs,
    pbc_check_trajectory_inputs,
)
from gmx_agent.skills.registry import register

_PROJECTION_COMPONENTS = 2


class PcaParams(TrajectorySelectionParams):
    selection: str = Field(
        default="protein and name CA",
        description=(
            "MDAnalysis atom selection string used to fit PCA and project coordinates. "
            "Default: 'protein and name CA', matching the rmsd/rmsf alpha-carbon "
            "convention on the bundled demo trajectory."
        ),
    )
    n_components: int = Field(
        default=10,
        ge=1,
        description=(
            "Number of principal components to fit and report variance fractions for. "
            "Default: 10. Projection artifacts always use the first two fitted "
            "components when available."
        ),
    )
    align: bool = Field(
        default=True,
        description=(
            "Least-squares superpose every frame onto the first frame (over the "
            "same selection) before accumulating the covariance matrix, so the "
            "components describe internal motion instead of rigid-body drift. "
            "Default: True, matching `gmx covar`, which fits by default. Disable "
            "with --no-align only when the rigid-body motion is itself the subject."
        ),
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


def _frame_parallel_warning() -> str:
    return (
        "pca does not support frame-level parallel execution: the covariance matrix "
        "requires the mean structure over the full trajectory, so this run proceeds "
        "serially."
    )


@register
class PcaSkill(Skill[PcaParams]):
    name = "pca"
    description = (
        "Principal component analysis with variance contribution fractions and "
        "trajectory projections on the first two components."
    )
    produces = ("pca_variance", "pca_projection", "table", "plot")
    Params = PcaParams
    supports_frame_parallel = False
    # See `Skill.calls_backend`: this skill calls MDAnalysis's `PCA` class
    # directly (module docstring), never `ctx.backend.compute_*`, so its
    # `SkillResult.backend_used` reports only the run's configured default
    # backend, not a backend this skill actually delegated computation to.
    calls_backend = False

    def describe_inputs(self, params: PcaParams, *, strict_hash: bool = False) -> list[InputFile]:
        return describe_trajectory_inputs(params, strict_hash=strict_hash)

    def pbc_check_inputs(self, params: PcaParams) -> PbcCheckInputs:
        return pbc_check_trajectory_inputs(params, selection=params.selection)

    def run(self, ctx: SkillContext, params: PcaParams) -> SkillResult:
        start = time.monotonic()
        topology, trajectory = _resolve_input_paths(params)
        warnings: list[str] = []
        if ctx.frame_parallel and not self.supports_frame_parallel:
            warnings.append(_frame_parallel_warning())

        universe = mda.Universe(str(topology), str(trajectory), in_memory=params.align)
        atomgroup = _select_atoms_or_raise(universe, params.selection)
        if params.align:
            AlignTraj(universe, universe, select=params.selection, in_memory=True).run()

        analysis = PCA(universe, select=params.selection, n_components=params.n_components)
        analysis.run()

        cumulated_variance = [float(value) for value in analysis.results.cumulated_variance]
        variance_fraction = _variance_fractions(cumulated_variance)
        n_components = len(variance_fraction)
        n_frames = universe.trajectory.n_frames

        n_projection_components = min(_PROJECTION_COMPONENTS, n_components)
        projection_angstrom = analysis.transform(atomgroup, n_components=n_projection_components)
        projection_nm = [
            angstrom_to_nm_series([float(row[component]) for row in projection_angstrom])
            for component in range(n_projection_components)
        ]

        variance_artifact = write_json_artifact(
            ctx.run_dir,
            kind="pca_variance",
            producer=self.name,
            relative_path=Path("artifacts") / self.name / "pca_variance.json",
            payload={
                "component_index": list(range(1, n_components + 1)),
                "variance_fraction": variance_fraction,
                "cumulated_variance": cumulated_variance,
            },
            units=None,
            meta={
                "n_components": n_components,
                "selection": params.selection,
                "n_frames": n_frames,
            },
        )
        projection_artifact = write_json_artifact(
            ctx.run_dir,
            kind="pca_projection",
            producer=self.name,
            relative_path=Path("artifacts") / self.name / "pca_projection.json",
            payload={
                "frame_index": list(range(n_frames)),
                "projection_nm": {
                    f"pc{index + 1}": projection_nm[index]
                    for index in range(n_projection_components)
                },
            },
            units="nm",
            meta={
                "n_projection_components": n_projection_components,
                "selection": params.selection,
                "n_frames": n_frames,
            },
        )
        ctx.artifacts.add(variance_artifact)
        ctx.artifacts.add(projection_artifact)
        table_header = ["frame_index", "pc1_nm"]
        table_rows = [[index, projection_nm[0][index]] for index in range(n_frames)]
        if n_projection_components > 1:
            table_header.append("pc2_nm")
            table_rows = [
                [index, projection_nm[0][index], projection_nm[1][index]]
                for index in range(n_frames)
            ]
        table_artifact = write_csv_artifact(
            ctx.run_dir,
            kind="table",
            producer=self.name,
            relative_path=Path("artifacts") / self.name / "pca_projection.csv",
            header=table_header,
            rows=table_rows,
            units="nm",
            meta={"n_frames": n_frames, "selection": params.selection},
        )
        pc2_for_plot = projection_nm[1] if n_projection_components > 1 else projection_nm[0]
        plot_artifact = write_figure_artifact(
            ctx.run_dir,
            kind="plot",
            producer=self.name,
            relative_path=Path("artifacts") / self.name / "pca_plot.png",
            figure=plot_pca_scree_and_projection(
                variance_fraction,
                projection_nm[0],
                pc2_for_plot,
            ),
            meta={"n_components": n_components, "n_frames": n_frames},
        )
        ctx.artifacts.add(table_artifact)
        ctx.artifacts.add(plot_artifact)

        input_files = self.describe_inputs(params, strict_hash=ctx.strict_hash)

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

        return SkillResult(
            skill=self.name,
            status=SkillStatus.OK,
            metrics=metrics,
            warnings=warnings,
            duration_s=time.monotonic() - start,
            backend_used=ctx.backend.name,
            cache_hit=False,
            artifacts=[variance_artifact, projection_artifact, table_artifact, plot_artifact],
            input_files=input_files,
        )
