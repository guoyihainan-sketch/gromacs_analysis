"""RMSD skill: root-mean-square deviation of a trajectory against its first frame.

The tracer bullet for the whole framework -- see ticket 03. `--demo` runs
against MDAnalysis's own bundled AdK test trajectory so the command works
with no GROMACS, no Ollama, and no user-supplied data.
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
from gmx_agent.core.plotting import plot_rmsd_timeseries
from gmx_agent.core.skill import Metric, MetricKind, Skill, SkillContext, SkillResult, SkillStatus
from gmx_agent.skills.registry import register

# Plateau heuristic for "has RMSD converged": compare the coefficient of
# variation (std/mean) of the second half of the trajectory against this
# threshold. This is a simple, documented heuristic, not a rigorous
# convergence test -- a fuller treatment is out of scope for this ticket.
CONVERGENCE_COEFFICIENT_OF_VARIATION_THRESHOLD = 0.1


class RmsdParams(BaseModel):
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
            "MDAnalysis atom selection string used to compute RMSD. Default: "
            "'protein and name CA', the alpha-carbon-backbone convention used in "
            "MDAnalysis's own RMSD user-guide tutorial."
        ),
    )


def _require_existing_trajectory_files(topology: Path, trajectory: Path) -> None:
    for cli_flag, path in (("--topology", topology), ("--trajectory", trajectory)):
        if not path.exists():
            raise UserInputError(
                f"{cli_flag} file not found: {path}. Check the path, or pass --demo to "
                "run against the bundled MDAnalysis sample trajectory instead."
            )


def _resolve_input_paths(params: RmsdParams) -> tuple[Path, Path]:
    if params.demo:
        return _resolve_demo_files()
    if params.trajectory is None or params.topology is None:
        raise UserInputError("Both --trajectory and --topology are required unless --demo is set.")
    topology, trajectory = params.topology, params.trajectory
    _require_existing_trajectory_files(topology, trajectory)
    return topology, trajectory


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


def _is_converged(rmsd_nm: list[float]) -> bool:
    tail = rmsd_nm[len(rmsd_nm) // 2 :]
    if not tail:
        return False
    tail_mean = statistics.fmean(tail)
    if tail_mean == 0:
        return True
    tail_std = statistics.pstdev(tail) if len(tail) > 1 else 0.0
    return (tail_std / tail_mean) < CONVERGENCE_COEFFICIENT_OF_VARIATION_THRESHOLD


@register
class RmsdSkill(Skill[RmsdParams]):
    name = "rmsd"
    description = "Root-mean-square deviation of a trajectory against its first frame."
    # `produces` is artifact *kinds*, not metric names (the PRD's DAG and
    # ArtifactStore.get(kind, ...) both key on this). rmsd emits exactly one
    # artifact here: the per-frame series as machine-readable JSON. The
    # unit-suffixed CSV table and plots are ticket 18's.
    produces = ("timeseries", "table", "plot")
    Params = RmsdParams
    required_capabilities = frozenset({Capability.RMSD})

    def describe_inputs(self, params: RmsdParams, *, strict_hash: bool = False) -> list[InputFile]:
        topology, trajectory = _resolve_input_paths(params)
        return [
            describe_input_file(topology, strict_hash=strict_hash),
            describe_input_file(trajectory, strict_hash=strict_hash),
        ]

    def pbc_check_inputs(self, params: RmsdParams) -> tuple[Path, Path]:
        return _resolve_input_paths(params)

    def run(self, ctx: SkillContext, params: RmsdParams) -> SkillResult:
        start = time.monotonic()
        topology, trajectory = _resolve_input_paths(params)

        backend_result = ctx.backend.compute_rmsd(
            topology=topology,
            trajectory=trajectory,
            selection=params.selection,
            frame_parallel=ctx.frame_parallel and self.supports_frame_parallel,
            n_workers=None,
        )
        rmsd_nm = backend_result.rmsd_nm
        n_frames = len(rmsd_nm)

        artifact = write_json_artifact(
            ctx.run_dir,
            kind="timeseries",
            producer=self.name,
            relative_path=Path("artifacts") / self.name / "rmsd_timeseries.json",
            payload={"rmsd_nm": rmsd_nm},
            units="nm",
            meta={"n_frames": n_frames, "selection": params.selection},
        )
        table_artifact = write_csv_artifact(
            ctx.run_dir,
            kind="table",
            producer=self.name,
            relative_path=Path("artifacts") / self.name / "rmsd_timeseries.csv",
            header=["frame_index", "rmsd_nm"],
            rows=[[index, value] for index, value in enumerate(rmsd_nm)],
            units="nm",
            meta={"n_frames": n_frames, "selection": params.selection},
        )
        converged = _is_converged(rmsd_nm)
        plot_artifact = write_figure_artifact(
            ctx.run_dir,
            kind="plot",
            producer=self.name,
            relative_path=Path("artifacts") / self.name / "rmsd_timeseries.png",
            figure=plot_rmsd_timeseries(rmsd_nm, converged=converged),
            meta={"n_frames": n_frames, "converged": converged},
        )
        ctx.artifacts.add(artifact)
        ctx.artifacts.add(table_artifact)
        ctx.artifacts.add(plot_artifact)

        input_files = self.describe_inputs(params, strict_hash=ctx.strict_hash)

        metrics = {
            "rmsd_mean": Metric(statistics.fmean(rmsd_nm), unit="nm"),
            "rmsd_max": Metric(max(rmsd_nm), unit="nm"),
            "rmsd_min": Metric(min(rmsd_nm), unit="nm"),
            "rmsd_std": Metric(statistics.pstdev(rmsd_nm) if n_frames > 1 else 0.0, unit="nm"),
            "n_frames": Metric(float(n_frames), kind=MetricKind.COUNT),
            "converged": Metric(1.0 if converged else 0.0, kind=MetricKind.BOOLEAN),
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
