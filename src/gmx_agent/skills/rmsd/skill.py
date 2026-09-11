"""RMSD skill: mass-weighted root-mean-square deviation against a reference structure.

Both backends mass-weight (`gmx rms` does so by default; the MDAnalysis
backend passes ``weights="mass"`` to match). They differ in *reference*: the
MDAnalysis path fits every frame against trajectory frame ``ref_frame``
(default 0), while `gmx rms` fits against the structure named by ``-s``,
i.e. the topology, and rejects a non-zero ``ref_frame``. On a trajectory
whose first frame is that structure and ``ref_frame`` is 0 the two agree;
otherwise the absolute values are offset. See ARCHITECTURE.md section 7.

The tracer bullet for the whole framework. `--demo` runs
against MDAnalysis's own bundled AdK test trajectory so the command works
with no GROMACS, no Ollama, and no user-supplied data.
"""

from __future__ import annotations

import statistics
from typing import ClassVar

from pydantic import Field

from gmx_agent.core.artifact import Artifact
from gmx_agent.core.capability import Capability
from gmx_agent.core.input_resolution import resolve_trajectory_input_paths as _resolve_input_paths
from gmx_agent.core.plotting import plot_rmsd_timeseries
from gmx_agent.core.skill import Metric, MetricKind, SkillContext, summary_metrics
from gmx_agent.skills.base import TrajectorySkill
from gmx_agent.skills.params import TrajectorySelectionParams
from gmx_agent.skills.registry import register

# Plateau heuristic for "has RMSD converged": compare the coefficient of
# variation (std/mean) of a trailing window against a CV threshold. Both
# quantities are RmsdParams fields (methodological choices). This is a
# simple, documented heuristic, not a rigorous convergence test.
# A tail mean at or below this is no displacement to assess, not a plateau.
# 1e-8 nm is far below float32 DCD coordinate noise (~1e-8 nm is 1e-7 Å);
# a real RMSD series sits orders of magnitude above it. CV with a zero mean
# is undefined; treating it as converged was the previous bug.
CONVERGENCE_MIN_TAIL_MEAN_NM = 1e-8
_CONVERGENCE_NOT_ASSESSED_WARNING = (
    "frames insufficient or trajectory has no displacement; convergence was not assessed"
)


class RmsdParams(TrajectorySelectionParams):
    convergence_cv_threshold: float = Field(
        default=0.1,
        gt=0.0,
        description="Tail CV threshold for converged. Default: 0.1.",
    )
    convergence_tail_fraction: float = Field(
        default=0.5,
        gt=0.0,
        le=1.0,
        description="Trailing window fraction. Default: 0.5.",
    )
    ref_frame: int = Field(
        default=0,
        ge=0,
        description="RMSD reference frame (MDA). Default: 0. gmx rejects nonzero.",
    )


def _is_converged(
    rmsd_nm: list[float],
    *,
    cv_threshold: float,
    tail_fraction: float,
) -> tuple[bool, str | None]:
    start = int(len(rmsd_nm) * (1.0 - tail_fraction))
    tail = rmsd_nm[start:]
    if len(tail) < 2:
        return False, _CONVERGENCE_NOT_ASSESSED_WARNING
    tail_mean = statistics.fmean(tail)
    if tail_mean <= CONVERGENCE_MIN_TAIL_MEAN_NM:
        return False, _CONVERGENCE_NOT_ASSESSED_WARNING
    tail_std = statistics.pstdev(tail)
    converged = (tail_std / tail_mean) < cv_threshold
    return converged, None


@register
class RmsdSkill(TrajectorySkill[RmsdParams]):
    name = "rmsd"
    description = "Mass-weighted root-mean-square deviation against a reference structure."
    # `produces` is artifact *kinds*, not metric names (the PRD's DAG and
    # ArtifactStore.get(kind, ...) both key on this). rmsd emits exactly one
    # artifact here: the per-frame series as machine-readable JSON. The
    # unit-suffixed CSV table and plots are produced alongside that series.
    produces = ("timeseries", "table", "plot")
    Params = RmsdParams
    required_capabilities = frozenset({Capability.RMSD})
    supports_frame_parallel: ClassVar[bool] = True

    def _compute(
        self, ctx: SkillContext, params: RmsdParams
    ) -> tuple[list[Artifact], dict[str, Metric], list[str]]:
        topology, trajectory = _resolve_input_paths(params)

        backend_result = ctx.backend.compute_rmsd(
            topology=topology,
            trajectory=trajectory,
            selection=params.selection,
            frame_parallel=ctx.frame_parallel and self.supports_frame_parallel,
            n_workers=ctx.n_workers,
            ref_frame=params.ref_frame,
            start=params.start,
            stop=params.stop,
            stride=params.stride,
        )
        rmsd_nm = backend_result.rmsd_nm
        n_frames = len(rmsd_nm)
        converged, convergence_warning = _is_converged(
            rmsd_nm,
            cv_threshold=params.convergence_cv_threshold,
            tail_fraction=params.convergence_tail_fraction,
        )
        metrics = summary_metrics("rmsd", rmsd_nm, unit="nm")
        metrics["n_frames"] = Metric(float(n_frames), kind=MetricKind.COUNT)
        metrics["converged"] = Metric(1.0 if converged else 0.0, kind=MetricKind.BOOLEAN)
        figure = plot_rmsd_timeseries(rmsd_nm, converged=converged)
        artifacts = [
            self.emit_json(
                ctx,
                payload={"rmsd_nm": rmsd_nm},
                filename="rmsd_timeseries.json",
                units="nm",
                meta={"n_frames": n_frames, "selection": params.selection},
            ),
            self.emit_table(
                ctx,
                header=["frame_index", "rmsd_nm"],
                rows=[[index, value] for index, value in enumerate(rmsd_nm)],
                filename="rmsd_timeseries.csv",
                units="nm",
                meta={"n_frames": n_frames, "selection": params.selection},
            ),
            self.emit_plot(
                ctx,
                figure=figure,
                filename="rmsd_timeseries.png",
                meta={"n_frames": n_frames, "converged": converged},
            ),
        ]
        warnings = list(backend_result.warnings)
        if convergence_warning is not None:
            warnings.append(convergence_warning)
        return artifacts, metrics, warnings
