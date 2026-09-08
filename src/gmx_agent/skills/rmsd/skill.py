"""RMSD skill: mass-weighted root-mean-square deviation against a reference structure.

Both backends mass-weight (`gmx rms` does so by default; the MDAnalysis
backend passes ``weights="mass"`` to match). They differ in *reference*: the
MDAnalysis path fits every frame against **frame 0 of the trajectory**, while
`gmx rms` fits against the structure named by ``-s``, i.e. the topology. On a
trajectory whose first frame is that structure the two agree; otherwise the
absolute values are offset. See ARCHITECTURE.md section 7.

The tracer bullet for the whole framework -- see ticket 03. `--demo` runs
against MDAnalysis's own bundled AdK test trajectory so the command works
with no GROMACS, no Ollama, and no user-supplied data.
"""

from __future__ import annotations

import statistics
import time
from pathlib import Path

from pydantic import Field

from gmx_agent.core.artifact import (
    InputFile,
    write_csv_artifact,
    write_figure_artifact,
    write_json_artifact,
)
from gmx_agent.core.capability import Capability
from gmx_agent.core.input_resolution import resolve_trajectory_input_paths as _resolve_input_paths
from gmx_agent.core.plotting import plot_rmsd_timeseries
from gmx_agent.core.skill import (
    Metric,
    MetricKind,
    PbcCheckInputs,
    Skill,
    SkillContext,
    SkillResult,
    SkillStatus,
)
from gmx_agent.skills.params import (
    TrajectorySelectionParams,
    describe_trajectory_inputs,
    pbc_check_trajectory_inputs,
)
from gmx_agent.skills.registry import register

# Plateau heuristic for "has RMSD converged": compare the coefficient of
# variation (std/mean) of the second half of the trajectory against this
# threshold. This is a simple, documented heuristic, not a rigorous
# convergence test -- a fuller treatment is out of scope for this ticket.
CONVERGENCE_COEFFICIENT_OF_VARIATION_THRESHOLD = 0.1


class RmsdParams(TrajectorySelectionParams):
    selection: str = Field(
        default="protein and name CA",
        description=(
            "MDAnalysis atom selection string used to compute RMSD. Default: "
            "'protein and name CA', the alpha-carbon-backbone convention used in "
            "MDAnalysis's own RMSD user-guide tutorial."
        ),
    )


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
    description = "Mass-weighted root-mean-square deviation against a reference structure."
    # `produces` is artifact *kinds*, not metric names (the PRD's DAG and
    # ArtifactStore.get(kind, ...) both key on this). rmsd emits exactly one
    # artifact here: the per-frame series as machine-readable JSON. The
    # unit-suffixed CSV table and plots are ticket 18's.
    produces = ("timeseries", "table", "plot")
    Params = RmsdParams
    required_capabilities = frozenset({Capability.RMSD})

    def describe_inputs(self, params: RmsdParams, *, strict_hash: bool = False) -> list[InputFile]:
        return describe_trajectory_inputs(params, strict_hash=strict_hash)

    def pbc_check_inputs(self, params: RmsdParams) -> PbcCheckInputs:
        return pbc_check_trajectory_inputs(params, selection=params.selection)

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
