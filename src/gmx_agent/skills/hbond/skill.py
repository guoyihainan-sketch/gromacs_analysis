"""Hydrogen-bond skill: per-frame hydrogen-bond counts and ranked donor-acceptor pairs.

Uses MDAnalysis's ``HydrogenBondAnalysis`` via ``Backend.compute_hbonds`` (ticket 12).
``--demo`` runs against the same bundled AdK trajectory as ``rmsd``/``rmsf``.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import ClassVar

from pydantic import Field

from gmx_agent.backends.base import HbondPairRanking
from gmx_agent.core.artifact import (
    Artifact,
    write_csv_artifact,
    write_figure_artifact,
    write_json_artifact,
)
from gmx_agent.core.capability import Capability
from gmx_agent.core.input_resolution import resolve_trajectory_input_paths as _resolve_input_paths
from gmx_agent.core.plotting import plot_hbond_timeseries
from gmx_agent.core.skill import Metric, MetricKind, SkillContext, summary_metrics
from gmx_agent.skills.base import TrajectorySkill
from gmx_agent.skills.params import TrajectoryInputParams
from gmx_agent.skills.registry import register


class HbondParams(TrajectoryInputParams):
    distance_cutoff_nm: float = Field(
        default=0.3,
        description=(
            "Maximum donor-acceptor distance (nm) for a hydrogen bond. Default: 0.3 nm "
            "(3.0 Å), matching MDAnalysis HydrogenBondAnalysis's default d_a_cutoff "
            "(see MDAnalysis.analysis.hydrogenbonds.HydrogenBondAnalysis documentation)."
        ),
    )
    angle_cutoff_deg: float = Field(
        default=150.0,
        description=(
            "Minimum donor-hydrogen-acceptor angle (degrees) for a hydrogen bond. "
            "Default: 150.0°, matching MDAnalysis HydrogenBondAnalysis's default "
            "d_h_a_angle_cutoff (see its class documentation)."
        ),
    )
    top_n_pairs: int = Field(
        default=5,
        description=(
            "Number of most frequent donor-acceptor residue pairs to report. "
            "Default: 5, a concise summary size for CLI output and artifacts."
        ),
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
    # MDAnalysis HydrogenBondAnalysis evaluates bonds frame-by-frame; ticket
    # 08/16 will wire real parallel execution -- this flag is the ledger record.
    supports_frame_parallel: ClassVar[bool] = True

    def _compute(
        self, ctx: SkillContext, params: HbondParams
    ) -> tuple[list[Artifact], dict[str, Metric], list[str]]:
        topology, trajectory = _resolve_input_paths(params)

        backend_result = ctx.backend.compute_hbonds(
            topology=topology,
            trajectory=trajectory,
            distance_cutoff_nm=params.distance_cutoff_nm,
            angle_cutoff_deg=params.angle_cutoff_deg,
            top_n_pairs=params.top_n_pairs,
            frame_parallel=ctx.frame_parallel and self.supports_frame_parallel,
            n_workers=ctx.n_workers,
        )
        hbond_count = [float(count) for count in backend_result.hbond_count]
        top_pairs = backend_result.top_pairs
        n_frames = len(hbond_count)

        timeseries_artifact = write_json_artifact(
            ctx.run_dir,
            kind="timeseries",
            producer=self.name,
            relative_path=self._artifact_path("hbond_timeseries.json"),
            payload={"hbond_count": backend_result.hbond_count},
            units=None,
            meta={
                "n_frames": n_frames,
                "distance_cutoff_nm": params.distance_cutoff_nm,
                "angle_cutoff_deg": params.angle_cutoff_deg,
            },
        )
        pair_rankings_artifact = write_json_artifact(
            ctx.run_dir,
            kind="pair_rankings",
            producer=self.name,
            relative_path=self._artifact_path("hbond_pair_rankings.json"),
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
            units=None,
            meta={"top_n_pairs": params.top_n_pairs},
        )
        table_artifact = write_csv_artifact(
            ctx.run_dir,
            kind="table",
            producer=self.name,
            relative_path=self._artifact_path("hbond_timeseries.csv"),
            header=["frame_index", "hbond_count"],
            rows=[[index, count] for index, count in enumerate(backend_result.hbond_count)],
            meta={"n_frames": n_frames},
        )
        plot_artifact = write_figure_artifact(
            ctx.run_dir,
            kind="plot",
            producer=self.name,
            relative_path=self._artifact_path("hbond_timeseries.png"),
            figure=plot_hbond_timeseries(backend_result.hbond_count),
            meta={"n_frames": n_frames},
        )
        metrics = {
            **summary_metrics("hbond", hbond_count, unit=""),
            "n_frames": Metric(float(n_frames), kind=MetricKind.COUNT),
            "top_pairs": Metric(_format_top_pairs(top_pairs), kind=MetricKind.TEXT),
        }
        return (
            [timeseries_artifact, pair_rankings_artifact, table_artifact, plot_artifact],
            metrics,
            [],
        )
