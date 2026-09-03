"""Hydrogen-bond skill: per-frame hydrogen-bond counts and ranked donor-acceptor pairs.

Uses MDAnalysis's ``HydrogenBondAnalysis`` via ``Backend.compute_hbonds`` (ticket 12).
``--demo`` runs against the same bundled AdK trajectory as ``rmsd``/``rmsf``.
"""

from __future__ import annotations

import statistics
import time
from collections.abc import Sequence
from pathlib import Path
from typing import ClassVar

from pydantic import BaseModel, Field

from gmx_agent.backends.base import HbondPairRanking
from gmx_agent.core.artifact import (
    InputFile,
    describe_input_file,
    write_csv_artifact,
    write_figure_artifact,
    write_json_artifact,
)
from gmx_agent.core.capability import Capability
from gmx_agent.core.errors import UserInputError
from gmx_agent.core.plotting import plot_hbond_timeseries
from gmx_agent.core.skill import Metric, MetricKind, Skill, SkillContext, SkillResult, SkillStatus
from gmx_agent.skills.registry import register


class HbondParams(BaseModel):
    trajectory: Path | None = Field(
        default=None,
        description=(
            "Path to the trajectory file (e.g. .dcd/.xtc). Required unless --demo is "
            "set. Default: None, since there is no sensible trajectory to guess."
        ),
    )
    topology: Path | None = Field(
        default=None,
        description=(
            "Path to the topology file (e.g. .psf/.gro/.pdb) describing the same "
            "system as --trajectory. Required unless --demo is set. Default: None."
        ),
    )
    demo: bool = Field(
        default=False,
        description=(
            "Run against the bundled MDAnalysis AdK test trajectory (from the "
            "optional MDAnalysisTests package) instead of --trajectory/--topology. "
            "Default: False, so real data is used whenever it is supplied."
        ),
    )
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


def _require_existing_trajectory_files(topology: Path, trajectory: Path) -> None:
    for cli_flag, path in (("--topology", topology), ("--trajectory", trajectory)):
        if not path.exists():
            raise UserInputError(
                f"{cli_flag} file not found: {path}. Check the path, or pass --demo to "
                "run against the bundled MDAnalysis sample trajectory instead."
            )


def _resolve_demo_files() -> tuple[Path, Path]:
    try:
        from MDAnalysis.tests.datafiles import DCD, PSF
    except ImportError as exc:
        raise UserInputError(
            "The --demo dataset requires the optional 'MDAnalysisTests' package, "
            "which is not installed. Install it with `uv sync --group test`, or "
            "supply --trajectory and --topology to analyse your own data."
        ) from exc
    return Path(PSF), Path(DCD)


def _resolve_input_paths(params: HbondParams) -> tuple[Path, Path]:
    if params.demo:
        return _resolve_demo_files()
    if params.trajectory is None or params.topology is None:
        raise UserInputError("Both --trajectory and --topology are required unless --demo is set.")
    topology, trajectory = params.topology, params.trajectory
    _require_existing_trajectory_files(topology, trajectory)
    return topology, trajectory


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
class HbondSkill(Skill[HbondParams]):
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

    def describe_inputs(self, params: HbondParams, *, strict_hash: bool = False) -> list[InputFile]:
        topology, trajectory = _resolve_input_paths(params)
        return [
            describe_input_file(topology, strict_hash=strict_hash),
            describe_input_file(trajectory, strict_hash=strict_hash),
        ]

    def pbc_check_inputs(self, params: HbondParams) -> tuple[Path, Path]:
        return _resolve_input_paths(params)

    def run(self, ctx: SkillContext, params: HbondParams) -> SkillResult:
        start = time.monotonic()
        topology, trajectory = _resolve_input_paths(params)

        backend_result = ctx.backend.compute_hbonds(
            topology=topology,
            trajectory=trajectory,
            distance_cutoff_nm=params.distance_cutoff_nm,
            angle_cutoff_deg=params.angle_cutoff_deg,
            top_n_pairs=params.top_n_pairs,
            frame_parallel=ctx.frame_parallel and self.supports_frame_parallel,
            n_workers=None,
        )
        hbond_count = backend_result.hbond_count
        top_pairs = backend_result.top_pairs
        n_frames = len(hbond_count)

        timeseries_artifact = write_json_artifact(
            ctx.run_dir,
            kind="timeseries",
            producer=self.name,
            relative_path=Path("artifacts") / self.name / "hbond_timeseries.json",
            payload={"hbond_count": hbond_count},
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
            relative_path=Path("artifacts") / self.name / "hbond_pair_rankings.json",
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
        ctx.artifacts.add(timeseries_artifact)
        ctx.artifacts.add(pair_rankings_artifact)
        table_artifact = write_csv_artifact(
            ctx.run_dir,
            kind="table",
            producer=self.name,
            relative_path=Path("artifacts") / self.name / "hbond_timeseries.csv",
            header=["frame_index", "hbond_count"],
            rows=[[index, count] for index, count in enumerate(hbond_count)],
            meta={"n_frames": n_frames},
        )
        plot_artifact = write_figure_artifact(
            ctx.run_dir,
            kind="plot",
            producer=self.name,
            relative_path=Path("artifacts") / self.name / "hbond_timeseries.png",
            figure=plot_hbond_timeseries(hbond_count),
            meta={"n_frames": n_frames},
        )
        ctx.artifacts.add(table_artifact)
        ctx.artifacts.add(plot_artifact)

        input_files = self.describe_inputs(params, strict_hash=ctx.strict_hash)

        metrics = {
            "hbond_mean": Metric(statistics.fmean(hbond_count)),
            "hbond_max": Metric(float(max(hbond_count))),
            "hbond_min": Metric(float(min(hbond_count))),
            "hbond_std": Metric(statistics.pstdev(hbond_count) if n_frames > 1 else 0.0),
            "n_frames": Metric(float(n_frames), kind=MetricKind.COUNT),
            "top_pairs": Metric(_format_top_pairs(top_pairs), kind=MetricKind.TEXT),
        }

        return SkillResult(
            skill=self.name,
            status=SkillStatus.OK,
            metrics=metrics,
            warnings=[],
            duration_s=time.monotonic() - start,
            backend_used=ctx.backend.name,
            cache_hit=False,
            artifacts=[timeseries_artifact, pair_rankings_artifact, table_artifact, plot_artifact],
            input_files=input_files,
        )
