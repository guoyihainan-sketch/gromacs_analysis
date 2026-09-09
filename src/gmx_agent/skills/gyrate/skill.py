"""Gyrate skill: per-frame radius of gyration and principal-axis components.

Uses the project-local ``GyrateAnalysis`` class, which declares
frame-level parallelism via MDAnalysis's ``AnalysisBase`` extension points.
``--demo`` runs against the same bundled MDAnalysis AdK trajectory as the
other analysis skills.
"""

from __future__ import annotations

import statistics
from typing import ClassVar

from pydantic import Field

from gmx_agent.core.artifact import Artifact
from gmx_agent.core.capability import Capability
from gmx_agent.core.input_resolution import resolve_trajectory_input_paths as _resolve_input_paths
from gmx_agent.core.plotting import plot_gyrate_timeseries_and_histogram
from gmx_agent.core.skill import Metric, MetricKind, SkillContext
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
        artifacts, metrics = self._emit_timeseries_bundle(
            ctx,
            payload={
                "gyrate_nm": gyrate_nm,
                "axis1_nm": axis1_nm,
                "axis2_nm": axis2_nm,
                "axis3_nm": axis3_nm,
            },
            csv_header=["frame_index", "gyrate_nm", "axis1_nm", "axis2_nm", "axis3_nm"],
            rows=[
                [index, gyrate_nm[index], axis1_nm[index], axis2_nm[index], axis3_nm[index]]
                for index in range(n_frames)
            ],
            plot_fn=lambda: plot_gyrate_timeseries_and_histogram(gyrate_nm),
            metrics_prefix="gyrate",
            unit="nm",
            json_filename="gyrate_timeseries.json",
            plot_filename="gyrate_plot.png",
            json_meta={"n_frames": n_frames, "selection": params.selection},
            csv_meta={"n_frames": n_frames, "selection": params.selection},
            plot_meta={"n_frames": n_frames, "selection": params.selection},
            json_units="nm",
            csv_units="nm",
            series=gyrate_nm,
            extra_metrics={
                "axis1_mean": Metric(statistics.fmean(axis1_nm), unit="nm"),
                "axis2_mean": Metric(statistics.fmean(axis2_nm), unit="nm"),
                "axis3_mean": Metric(statistics.fmean(axis3_nm), unit="nm"),
                "n_frames": Metric(float(n_frames), kind=MetricKind.COUNT),
            },
        )
        return artifacts, metrics, []
