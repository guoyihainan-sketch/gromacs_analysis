"""Gyrate skill: per-frame radius of gyration and principal-axis components.

Uses the project-local ``GyrateAnalysis`` class (ticket 13) which declares
frame-level parallelism via MDAnalysis's ``AnalysisBase`` extension points.
``--demo`` runs against the same bundled MDAnalysis AdK trajectory as the
other analysis skills.
"""

from __future__ import annotations

import statistics
from typing import ClassVar

from pydantic import Field

from gmx_agent.core.artifact import (
    Artifact,
    write_csv_artifact,
    write_figure_artifact,
    write_json_artifact,
)
from gmx_agent.core.capability import Capability
from gmx_agent.core.input_resolution import resolve_trajectory_input_paths as _resolve_input_paths
from gmx_agent.core.plotting import plot_gyrate_timeseries_and_histogram
from gmx_agent.core.skill import Metric, MetricKind, SkillContext, summary_metrics
from gmx_agent.skills.base import TrajectorySkill
from gmx_agent.skills.params import TrajectorySelectionParams
from gmx_agent.skills.registry import register


class GyrateParams(TrajectorySelectionParams):
    selection: str = Field(
        default="protein and name CA",
        description=(
            "MDAnalysis atom selection string used to compute radius of gyration. "
            "Default: 'protein and name CA', the same alpha-carbon convention "
            "the rmsd and rmsf skills use."
        ),
    )


@register
class GyrateSkill(TrajectorySkill[GyrateParams]):
    name = "gyrate"
    description = "Radius of gyration with principal-axis components over time."
    produces = ("timeseries", "table", "plot")
    Params = GyrateParams
    required_capabilities = frozenset({Capability.GYRATE})
    supports_frame_parallel: ClassVar[bool] = True

    def _compute(
        self, ctx: SkillContext, params: GyrateParams
    ) -> tuple[list[Artifact], dict[str, Metric], list[str]]:
        topology, trajectory = _resolve_input_paths(params)

        backend_result = ctx.backend.compute_gyrate(
            topology=topology,
            trajectory=trajectory,
            selection=params.selection,
            frame_parallel=ctx.frame_parallel and self.supports_frame_parallel,
            n_workers=ctx.n_workers,
        )
        gyrate_nm = backend_result.gyrate_nm
        axis1_nm = backend_result.axis1_nm
        axis2_nm = backend_result.axis2_nm
        axis3_nm = backend_result.axis3_nm
        n_frames = len(gyrate_nm)

        artifact = write_json_artifact(
            ctx.run_dir,
            kind="timeseries",
            producer=self.name,
            relative_path=self._artifact_path("gyrate_timeseries.json"),
            payload={
                "gyrate_nm": gyrate_nm,
                "axis1_nm": axis1_nm,
                "axis2_nm": axis2_nm,
                "axis3_nm": axis3_nm,
            },
            units="nm",
            meta={"n_frames": n_frames, "selection": params.selection},
        )
        table_artifact = write_csv_artifact(
            ctx.run_dir,
            kind="table",
            producer=self.name,
            relative_path=self._artifact_path("gyrate_timeseries.csv"),
            header=["frame_index", "gyrate_nm", "axis1_nm", "axis2_nm", "axis3_nm"],
            rows=[
                [index, gyrate_nm[index], axis1_nm[index], axis2_nm[index], axis3_nm[index]]
                for index in range(n_frames)
            ],
            units="nm",
            meta={"n_frames": n_frames, "selection": params.selection},
        )
        plot_artifact = write_figure_artifact(
            ctx.run_dir,
            kind="plot",
            producer=self.name,
            relative_path=self._artifact_path("gyrate_plot.png"),
            figure=plot_gyrate_timeseries_and_histogram(gyrate_nm),
            meta={"n_frames": n_frames, "selection": params.selection},
        )
        metrics = {
            **summary_metrics("gyrate", gyrate_nm, unit="nm"),
            "axis1_mean": Metric(statistics.fmean(axis1_nm), unit="nm"),
            "axis2_mean": Metric(statistics.fmean(axis2_nm), unit="nm"),
            "axis3_mean": Metric(statistics.fmean(axis3_nm), unit="nm"),
            "n_frames": Metric(float(n_frames), kind=MetricKind.COUNT),
        }
        return [artifact, table_artifact, plot_artifact], metrics, []
