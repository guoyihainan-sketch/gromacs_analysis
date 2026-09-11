"""Hydrogen-bond skill: per-frame hydrogen-bond counts and ranked donor-acceptor pairs.

Uses MDAnalysis's ``HydrogenBondAnalysis`` via ``Backend.compute_hbonds``.
``--selection`` defaults to the whole system (``all``); ``--demo`` still
runs against the same bundled AdK trajectory as ``rmsd``/``rmsf``.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import ClassVar

from pydantic import Field

from gmx_agent.backends.base import HbondPairRanking
from gmx_agent.core.artifact import Artifact
from gmx_agent.core.capability import Capability
from gmx_agent.core.input_resolution import resolve_trajectory_input_paths as _resolve_input_paths
from gmx_agent.core.plotting import plot_hbond_timeseries
from gmx_agent.core.skill import Metric, MetricKind, SkillContext, summary_metrics
from gmx_agent.skills.base import TrajectorySkill
from gmx_agent.skills.params import TrajectorySelectionParams
from gmx_agent.skills.registry import register


class HbondParams(TrajectorySelectionParams):
    selection: str = Field(
        default="all",
        description="Atoms to count H-bonds on. Default all, not CA.",
    )
    distance_cutoff_nm: float = Field(
        default=0.3,
        description="Max donor-acceptor distance in nm. Default: 0.3.",
    )
    angle_cutoff_deg: float = Field(
        default=150.0,
        description="Min D-H-A angle in degrees. Default: 150.",
    )
    top_n_pairs: int = Field(
        default=5,
        description="Most frequent donor-acceptor pairs. Default: 5.",
    )


def _format_top_pairs(pairs: Sequence[HbondPairRanking]) -> str:
    if not pairs:
        return "none"
    return ", ".join(
        (
            f"{pair.donor_resname}{pair.donor_resid}-"
            f"{pair.acceptor_resname}{pair.acceptor_resid} ({pair.occurrence_count})"
        )
        for pair in pairs
    )


@register
class HbondSkill(TrajectorySkill[HbondParams]):
    name = "hbond"
    description = "Hydrogen-bond count per frame with ranked donor-acceptor residue pairs."
    # Per-frame counts reuse the timeseries kind (same shape as rmsd). Pair
    # rankings are a separate tabular kind because downstream DAG steps may
    # consume one without the other.
    produces = ("timeseries", "pair_rankings", "table", "plot")
    Params = HbondParams
    required_capabilities = frozenset({Capability.HBOND})
    # MDAnalysis HydrogenBondAnalysis evaluates bonds frame-by-frame, so
    # this skill opts into frame-level parallel execution.
    supports_frame_parallel: ClassVar[bool] = True

    def _compute(
        self, ctx: SkillContext, params: HbondParams
    ) -> tuple[list[Artifact], dict[str, Metric], list[str]]:
        topology, trajectory = _resolve_input_paths(params)

        backend_result = ctx.backend.compute_hbonds(
            topology=topology,
            trajectory=trajectory,
            selection=params.selection,
            distance_cutoff_nm=params.distance_cutoff_nm,
            angle_cutoff_deg=params.angle_cutoff_deg,
            top_n_pairs=params.top_n_pairs,
            frame_parallel=ctx.frame_parallel and self.supports_frame_parallel,
            n_workers=ctx.n_workers,
            start=params.start,
            stop=params.stop,
            stride=params.stride,
        )
        hbond_count = [float(count) for count in backend_result.hbond_count]
        top_pairs = backend_result.top_pairs
        n_frames = len(hbond_count)

        metrics = summary_metrics("hbond", hbond_count, unit="")
        metrics["n_frames"] = Metric(float(n_frames), kind=MetricKind.COUNT)
        metrics["top_pairs"] = Metric(_format_top_pairs(top_pairs), kind=MetricKind.TEXT)
        figure = plot_hbond_timeseries(backend_result.hbond_count)
        artifacts = [
            self.emit_json(
                ctx,
                payload={"hbond_count": backend_result.hbond_count},
                filename="hbond_timeseries.json",
                meta={
                    "n_frames": n_frames,
                    "distance_cutoff_nm": params.distance_cutoff_nm,
                    "angle_cutoff_deg": params.angle_cutoff_deg,
                },
            ),
            self.emit_json(
                ctx,
                payload={
                    "top_pairs": [
                        {
                            "donor_resname": pair.donor_resname,
                            "donor_resid": pair.donor_resid,
                            "acceptor_resname": pair.acceptor_resname,
                            "acceptor_resid": pair.acceptor_resid,
                            "occurrence_count": pair.occurrence_count,
                        }
                        for pair in top_pairs
                    ]
                },
                filename="hbond_pair_rankings.json",
                kind="pair_rankings",
                meta={"top_n_pairs": params.top_n_pairs},
            ),
            self.emit_table(
                ctx,
                header=["frame_index", "hbond_count"],
                rows=[[index, count] for index, count in enumerate(backend_result.hbond_count)],
                filename="hbond_timeseries.csv",
                meta={"n_frames": n_frames},
            ),
            self.emit_plot(
                ctx,
                figure=figure,
                filename="hbond_timeseries.png",
                meta={"n_frames": n_frames},
            ),
        ]
        return artifacts, metrics, []
