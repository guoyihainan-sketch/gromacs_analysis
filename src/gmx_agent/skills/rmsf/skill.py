"""RMSF skill: per-residue root-mean-square fluctuation, plus automatic
detection of contiguous high-flexibility residue ranges.

The second analysis capability after `rmsd`: this file, its `SKILL.md`,
and its tests are the *only* things this skill needed added, given
`Capability.RMSF` and `Backend.compute_rmsf` already exist. `--demo` runs
against the same bundled MDAnalysis AdK trajectory as `rmsd --demo`, so the
command works with no GROMACS, no Ollama, and no user-supplied data.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import ClassVar

from pydantic import Field

from gmx_agent.core.artifact import Artifact
from gmx_agent.core.capability import Capability
from gmx_agent.core.input_resolution import resolve_trajectory_input_paths as _resolve_input_paths
from gmx_agent.core.plotting import plot_rmsf_per_residue
from gmx_agent.core.skill import Metric, MetricKind, SkillContext, summary_metrics
from gmx_agent.skills.base import TrajectorySkill
from gmx_agent.skills.params import TrajectorySelectionParams
from gmx_agent.skills.registry import register


class RmsfParams(TrajectorySelectionParams):
    threshold_percentile: float = Field(
        default=75.0,
        description="RMSF percentile for flexible regions. Default: 75.0.",
    )


def find_flexible_regions(
    resids: Sequence[int], rmsf_nm: Sequence[float], *, threshold_percentile: float
) -> list[tuple[int, int]]:
    """Group residues whose RMSF is at or above the given percentile into
    contiguous (start, end) ranges.

    Ported from the legacy project's `find_flexible_regions`
    (`utils/xvg_parser.py`, around line 202 on `origin/master`): same
    judgement rule (percentile threshold -> contiguous-run grouping), not
    its `.xvg`-file-parsing plumbing, since callers here already hold
    per-residue values in memory. `resids` must be sorted ascending with no
    duplicates, which is exactly what `Backend.compute_rmsf` returns.
    """
    if not resids:
        return []

    sorted_values = sorted(rmsf_nm)
    clamped_percentile = max(0.0, min(100.0, threshold_percentile))
    index = int((clamped_percentile / 100.0) * (len(sorted_values) - 1))
    threshold = sorted_values[index]

    regions: list[tuple[int, int]] = []
    in_region = False
    region_start = resids[0]
    prev_resid = resids[0]
    for resid, value in zip(resids, rmsf_nm, strict=True):
        if value >= threshold:
            if not in_region:
                in_region = True
                region_start = resid
        elif in_region:
            regions.append((region_start, prev_resid))
            in_region = False
        prev_resid = resid
    if in_region:
        regions.append((region_start, prev_resid))
    return regions


def _format_flexible_regions(regions: Sequence[tuple[int, int]]) -> str:
    if not regions:
        return "none"
    return ", ".join(f"{start}-{end}" for start, end in regions)


@register
class RmsfSkill(TrajectorySkill[RmsfParams]):
    name = "rmsf"
    description = (
        "Per-residue root-mean-square fluctuation, with automatic flexible-region detection."
    )
    # Artifact *kind*, not a metric name. rmsf emits the per-residue series
    # as machine-readable JSON, plus a unit-suffixed CSV table and a plot.
    produces = ("per_residue", "table", "plot")
    Params = RmsfParams
    required_capabilities = frozenset({Capability.RMSF})
    supports_frame_parallel: ClassVar[bool] = False
    frame_parallel_unsupported_reason = (
        "rmsf does not support frame-level parallel execution: MDAnalysis's RMSF "
        "implementation cannot split-apply-combine across frames, so this run "
        "proceeds serially."
    )

    def _compute(
        self, ctx: SkillContext, params: RmsfParams
    ) -> tuple[list[Artifact], dict[str, Metric], list[str]]:
        topology, trajectory = _resolve_input_paths(params)
        backend_result = ctx.backend.compute_rmsf(
            topology=topology,
            trajectory=trajectory,
            selection=params.selection,
            frame_parallel=ctx.frame_parallel and self.supports_frame_parallel,
            n_workers=ctx.n_workers,
            start=params.start,
            stop=params.stop,
            stride=params.stride,
        )
        resids = backend_result.resids
        rmsf_nm = backend_result.rmsf_nm
        n_residues = len(resids)

        flexible_regions = find_flexible_regions(
            resids, rmsf_nm, threshold_percentile=params.threshold_percentile
        )
        metrics = summary_metrics("rmsf", rmsf_nm, unit="nm")
        metrics["n_residues"] = Metric(float(n_residues), kind=MetricKind.COUNT)
        metrics["n_flexible_regions"] = Metric(float(len(flexible_regions)), kind=MetricKind.COUNT)
        metrics["flexible_regions"] = Metric(
            _format_flexible_regions(flexible_regions), kind=MetricKind.TEXT
        )
        figure = plot_rmsf_per_residue(resids, rmsf_nm, flexible_regions)
        artifacts = [
            self.emit_json(
                ctx,
                payload={"resids": resids, "rmsf_nm": rmsf_nm},
                filename="rmsf_per_residue.json",
                kind="per_residue",
                units="nm",
                meta={
                    "n_residues": n_residues,
                    "selection": params.selection,
                    "threshold_percentile": params.threshold_percentile,
                    "flexible_regions": [list(region) for region in flexible_regions],
                },
            ),
            self.emit_table(
                ctx,
                header=["resid", "rmsf_nm"],
                rows=[[resid, value] for resid, value in zip(resids, rmsf_nm, strict=True)],
                filename="rmsf_per_residue.csv",
                units="nm",
                meta={"n_residues": n_residues, "selection": params.selection},
            ),
            self.emit_plot(
                ctx,
                figure=figure,
                filename="rmsf_per_residue.png",
                meta={
                    "n_residues": n_residues,
                    "flexible_regions": [list(region) for region in flexible_regions],
                },
            ),
        ]
        return artifacts, metrics, list(backend_result.warnings)
