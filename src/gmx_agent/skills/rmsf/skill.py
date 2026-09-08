"""RMSF skill: per-residue root-mean-square fluctuation, plus automatic
detection of contiguous high-flexibility residue ranges.

The second analysis capability after `rmsd` (ticket 03/04) -- see ticket
05's pluggability drill: this file, its `SKILL.md`, and its tests are the
*only* things this skill needed added, given `Capability.RMSF` and
`Backend.compute_rmsf` already exist (commit A of ticket 05). `--demo` runs
against the same bundled MDAnalysis AdK trajectory as `rmsd --demo`, so the
command works with no GROMACS, no Ollama, and no user-supplied data.
"""

from __future__ import annotations

from collections.abc import Sequence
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
from gmx_agent.core.plotting import plot_rmsf_per_residue
from gmx_agent.core.skill import Metric, MetricKind, SkillContext, summary_metrics
from gmx_agent.skills.base import TrajectorySkill
from gmx_agent.skills.params import TrajectorySelectionParams
from gmx_agent.skills.registry import register


class RmsfParams(TrajectorySelectionParams):
    selection: str = Field(
        default="protein and name CA",
        description=(
            "MDAnalysis atom selection string used to compute per-residue RMSF. "
            "Default: 'protein and name CA', the same alpha-carbon convention "
            "the rmsd skill uses, so results are directly comparable."
        ),
    )
    threshold_percentile: float = Field(
        default=75.0,
        description=(
            "Percentile of the per-residue RMSF distribution above which a residue "
            "counts as flexible, for grouping into contiguous regions. Default: 75.0, "
            "ported from the legacy project's find_flexible_regions default "
            "(utils/xvg_parser.py, pre-rewrite) -- not re-derived here."
        ),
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
    # Artifact *kind*, not a metric name -- see ticket 04's produces
    # correction. rmsf emits exactly one artifact: the per-residue series as
    # machine-readable JSON. Unit-suffixed CSV tables and plots are ticket
    # 18's; the human-readable report body is ticket 19's.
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
        )
        resids = backend_result.resids
        rmsf_nm = backend_result.rmsf_nm
        n_residues = len(resids)

        flexible_regions = find_flexible_regions(
            resids, rmsf_nm, threshold_percentile=params.threshold_percentile
        )

        artifact = write_json_artifact(
            ctx.run_dir,
            kind="per_residue",
            producer=self.name,
            relative_path=self._artifact_path("rmsf_per_residue.json"),
            payload={"resids": resids, "rmsf_nm": rmsf_nm},
            units="nm",
            meta={
                "n_residues": n_residues,
                "selection": params.selection,
                "threshold_percentile": params.threshold_percentile,
                "flexible_regions": [list(region) for region in flexible_regions],
            },
        )
        table_artifact = write_csv_artifact(
            ctx.run_dir,
            kind="table",
            producer=self.name,
            relative_path=self._artifact_path("rmsf_per_residue.csv"),
            header=["resid", "rmsf_nm"],
            rows=[[resid, value] for resid, value in zip(resids, rmsf_nm, strict=True)],
            units="nm",
            meta={"n_residues": n_residues, "selection": params.selection},
        )
        plot_artifact = write_figure_artifact(
            ctx.run_dir,
            kind="plot",
            producer=self.name,
            relative_path=self._artifact_path("rmsf_per_residue.png"),
            figure=plot_rmsf_per_residue(resids, rmsf_nm, flexible_regions),
            meta={
                "n_residues": n_residues,
                "flexible_regions": [list(region) for region in flexible_regions],
            },
        )
        metrics = {
            **summary_metrics("rmsf", rmsf_nm, unit="nm"),
            "n_residues": Metric(float(n_residues), kind=MetricKind.COUNT),
            "n_flexible_regions": Metric(float(len(flexible_regions)), kind=MetricKind.COUNT),
            "flexible_regions": Metric(
                _format_flexible_regions(flexible_regions), kind=MetricKind.TEXT
            ),
        }
        return [artifact, table_artifact, plot_artifact], metrics, list(backend_result.warnings)
