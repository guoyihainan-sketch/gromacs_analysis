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

import statistics
import time
from collections.abc import Sequence
from pathlib import Path
from typing import ClassVar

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
from gmx_agent.core.plotting import plot_rmsf_per_residue
from gmx_agent.core.skill import Metric, MetricKind, Skill, SkillContext, SkillResult, SkillStatus
from gmx_agent.skills.registry import register


class RmsfParams(BaseModel):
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


def _frame_parallel_warning() -> str:
    return (
        "rmsf does not support frame-level parallel execution: MDAnalysis's RMSF "
        "implementation cannot split-apply-combine across frames, so this run "
        "proceeds serially."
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


def _resolve_input_paths(params: RmsfParams) -> tuple[Path, Path]:
    if params.demo:
        return _resolve_demo_files()
    if params.trajectory is None or params.topology is None:
        raise UserInputError("Both --trajectory and --topology are required unless --demo is set.")
    topology, trajectory = params.topology, params.trajectory
    _require_existing_trajectory_files(topology, trajectory)
    return topology, trajectory


@register
class RmsfSkill(Skill[RmsfParams]):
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

    def describe_inputs(self, params: RmsfParams, *, strict_hash: bool = False) -> list[InputFile]:
        topology, trajectory = _resolve_input_paths(params)
        return [
            describe_input_file(topology, strict_hash=strict_hash),
            describe_input_file(trajectory, strict_hash=strict_hash),
        ]

    def pbc_check_inputs(self, params: RmsfParams) -> tuple[Path, Path]:
        return _resolve_input_paths(params)

    def run(self, ctx: SkillContext, params: RmsfParams) -> SkillResult:
        start = time.monotonic()
        topology, trajectory = _resolve_input_paths(params)
        warnings: list[str] = []
        if ctx.frame_parallel and not self.supports_frame_parallel:
            warnings.append(_frame_parallel_warning())

        backend_result = ctx.backend.compute_rmsf(
            topology=topology, trajectory=trajectory, selection=params.selection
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
            relative_path=Path("artifacts") / self.name / "rmsf_per_residue.json",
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
            relative_path=Path("artifacts") / self.name / "rmsf_per_residue.csv",
            header=["resid", "rmsf_nm"],
            rows=[[resid, value] for resid, value in zip(resids, rmsf_nm, strict=True)],
            units="nm",
            meta={"n_residues": n_residues, "selection": params.selection},
        )
        plot_artifact = write_figure_artifact(
            ctx.run_dir,
            kind="plot",
            producer=self.name,
            relative_path=Path("artifacts") / self.name / "rmsf_per_residue.png",
            figure=plot_rmsf_per_residue(resids, rmsf_nm, flexible_regions),
            meta={
                "n_residues": n_residues,
                "flexible_regions": [list(region) for region in flexible_regions],
            },
        )
        ctx.artifacts.add(artifact)
        ctx.artifacts.add(table_artifact)
        ctx.artifacts.add(plot_artifact)

        input_files = self.describe_inputs(params, strict_hash=ctx.strict_hash)

        metrics = {
            "rmsf_mean": Metric(statistics.fmean(rmsf_nm), unit="nm"),
            "rmsf_max": Metric(max(rmsf_nm), unit="nm"),
            "rmsf_min": Metric(min(rmsf_nm), unit="nm"),
            "rmsf_std": Metric(statistics.pstdev(rmsf_nm) if n_residues > 1 else 0.0, unit="nm"),
            "n_residues": Metric(float(n_residues), kind=MetricKind.COUNT),
            "n_flexible_regions": Metric(float(len(flexible_regions)), kind=MetricKind.COUNT),
            "flexible_regions": Metric(
                _format_flexible_regions(flexible_regions), kind=MetricKind.TEXT
            ),
        }

        return SkillResult(
            skill=self.name,
            status=SkillStatus.OK,
            metrics=metrics,
            warnings=warnings,
            duration_s=time.monotonic() - start,
            backend_used=ctx.backend.name,
            cache_hit=False,
            artifacts=[artifact, table_artifact, plot_artifact],
            input_files=input_files,
        )
