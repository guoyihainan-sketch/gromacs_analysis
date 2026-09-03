"""Gyrate skill: per-frame radius of gyration and principal-axis components.

Uses the project-local ``GyrateAnalysis`` class (ticket 13) which declares
frame-level parallelism via MDAnalysis's ``AnalysisBase`` extension points.
``--demo`` runs against the same bundled MDAnalysis AdK trajectory as the
other analysis skills.
"""

from __future__ import annotations

import statistics
import time
from pathlib import Path

from pydantic import BaseModel, Field

from gmx_agent.core.artifact import (
    InputFile,
    describe_input_file,
    write_csv_artifact,
    write_figure_artifact,
    write_json_artifact,
)
from gmx_agent.core.capability import Capability
from gmx_agent.core.errors import UserInputError
from gmx_agent.core.plotting import plot_gyrate_timeseries_and_histogram
from gmx_agent.core.skill import Metric, MetricKind, Skill, SkillContext, SkillResult, SkillStatus
from gmx_agent.skills.registry import register


class GyrateParams(BaseModel):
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
    selection: str = Field(
        default="protein and name CA",
        description=(
            "MDAnalysis atom selection string used to compute radius of gyration. "
            "Default: 'protein and name CA', the same alpha-carbon convention "
            "the rmsd and rmsf skills use."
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


def _resolve_input_paths(params: GyrateParams) -> tuple[Path, Path]:
    if params.demo:
        return _resolve_demo_files()
    if params.trajectory is None or params.topology is None:
        raise UserInputError("Both --trajectory and --topology are required unless --demo is set.")
    topology, trajectory = params.topology, params.trajectory
    _require_existing_trajectory_files(topology, trajectory)
    return topology, trajectory


@register
class GyrateSkill(Skill[GyrateParams]):
    name = "gyrate"
    description = "Radius of gyration with principal-axis components over time."
    produces = ("timeseries", "table", "plot")
    Params = GyrateParams
    required_capabilities = frozenset({Capability.GYRATE})

    def describe_inputs(
        self, params: GyrateParams, *, strict_hash: bool = False
    ) -> list[InputFile]:
        topology, trajectory = _resolve_input_paths(params)
        return [
            describe_input_file(topology, strict_hash=strict_hash),
            describe_input_file(trajectory, strict_hash=strict_hash),
        ]

    def pbc_check_inputs(self, params: GyrateParams) -> tuple[Path, Path]:
        return _resolve_input_paths(params)

    def run(self, ctx: SkillContext, params: GyrateParams) -> SkillResult:
        start = time.monotonic()
        topology, trajectory = _resolve_input_paths(params)

        backend_result = ctx.backend.compute_gyrate(
            topology=topology,
            trajectory=trajectory,
            selection=params.selection,
            frame_parallel=ctx.frame_parallel and self.supports_frame_parallel,
            n_workers=None,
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
            relative_path=Path("artifacts") / self.name / "gyrate_timeseries.json",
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
            relative_path=Path("artifacts") / self.name / "gyrate_timeseries.csv",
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
            relative_path=Path("artifacts") / self.name / "gyrate_plot.png",
            figure=plot_gyrate_timeseries_and_histogram(gyrate_nm),
            meta={"n_frames": n_frames, "selection": params.selection},
        )
        ctx.artifacts.add(artifact)
        ctx.artifacts.add(table_artifact)
        ctx.artifacts.add(plot_artifact)

        input_files = self.describe_inputs(params, strict_hash=ctx.strict_hash)

        axis1_mean = statistics.fmean(axis1_nm)
        axis2_mean = statistics.fmean(axis2_nm)
        axis3_mean = statistics.fmean(axis3_nm)

        metrics = {
            "gyrate_mean": Metric(statistics.fmean(gyrate_nm), unit="nm"),
            "gyrate_max": Metric(max(gyrate_nm), unit="nm"),
            "gyrate_min": Metric(min(gyrate_nm), unit="nm"),
            "gyrate_std": Metric(statistics.pstdev(gyrate_nm) if n_frames > 1 else 0.0, unit="nm"),
            "axis1_mean": Metric(axis1_mean, unit="nm"),
            "axis2_mean": Metric(axis2_mean, unit="nm"),
            "axis3_mean": Metric(axis3_mean, unit="nm"),
            "n_frames": Metric(float(n_frames), kind=MetricKind.COUNT),
        }

        return SkillResult(
            skill=self.name,
            status=SkillStatus.OK,
            metrics=metrics,
            warnings=[],
            duration_s=time.monotonic() - start,
            backend_used=ctx.backend.name,
            cache_hit=False,
            artifacts=[artifact, table_artifact, plot_artifact],
            input_files=input_files,
        )
