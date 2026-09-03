"""End-to-end distance skill: per-frame distance between the first and last
atom in an MDAnalysis selection.

Uses MDAnalysis directly inside the skill (no `Backend.compute_*` seam),
following the same pattern as `pca`. Frame-level parallel execution is
unsupported because each frame's distance depends on the full atom positions
at that timestep.
"""

from __future__ import annotations

import statistics
import time
from pathlib import Path

import matplotlib
import MDAnalysis as mda  # noqa: N813

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.figure import Figure
from MDAnalysis.exceptions import SelectionError
from pydantic import BaseModel, Field

from gmx_agent.core.artifact import (
    InputFile,
    describe_input_file,
    write_csv_artifact,
    write_figure_artifact,
    write_json_artifact,
)
from gmx_agent.core.errors import UserInputError
from gmx_agent.core.input_resolution import resolve_trajectory_input_paths as _resolve_input_paths
from gmx_agent.core.skill import Metric, MetricKind, Skill, SkillContext, SkillResult, SkillStatus
from gmx_agent.core.units import angstrom_to_nm
from gmx_agent.skills.registry import register


class End2EndParams(BaseModel):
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
            "MDAnalysis atom selection string; the first and last matched atoms "
            "define the endpoints. Default: 'protein and name CA', matching the "
            "alpha-carbon convention used by the other bundled-demo skills."
        ),
    )


def _select_atoms_or_raise(universe: mda.Universe, selection: str) -> mda.AtomGroup:
    try:
        atomgroup = universe.select_atoms(selection)
    except SelectionError as exc:
        raise UserInputError(
            f"Invalid --selection {selection!r}: {exc}. Check the atom selection "
            "syntax (see MDAnalysis's selection-string documentation)."
        ) from exc
    if len(atomgroup) < 2:
        raise UserInputError(
            f"--selection {selection!r} matched fewer than two atoms in this system."
        )
    return atomgroup


def _plot_end2end_timeseries(distance_nm: list[float]) -> Figure:
    frame_index = list(range(len(distance_nm)))
    figure, axis = plt.subplots(figsize=(8, 4))
    axis.plot(frame_index, distance_nm, color="steelblue", linewidth=1.0)
    axis.set_xlabel("frame_index")
    axis.set_ylabel("distance (nm)")
    axis.set_title("End-to-end distance time series")
    figure.tight_layout()
    return figure


@register
class End2EndSkill(Skill[End2EndParams]):
    name = "end2end"
    description = "End-to-end distance between first and last selected atom."
    produces = ("timeseries", "table", "plot")
    Params = End2EndParams
    supports_frame_parallel = False
    calls_backend = False

    def describe_inputs(
        self, params: End2EndParams, *, strict_hash: bool = False
    ) -> list[InputFile]:
        topology, trajectory = _resolve_input_paths(params)
        return [
            describe_input_file(topology, strict_hash=strict_hash),
            describe_input_file(trajectory, strict_hash=strict_hash),
        ]

    def pbc_check_inputs(self, params: End2EndParams) -> tuple[Path, Path]:
        return _resolve_input_paths(params)

    def run(self, ctx: SkillContext, params: End2EndParams) -> SkillResult:
        start = time.monotonic()
        topology, trajectory = _resolve_input_paths(params)
        universe = mda.Universe(str(topology), str(trajectory))
        atoms = _select_atoms_or_raise(universe, params.selection)
        first, last = atoms[0], atoms[-1]

        distances_nm: list[float] = []
        for _ts in universe.trajectory:
            delta = first.position - last.position
            distances_nm.append(angstrom_to_nm(float(np.linalg.norm(delta))))

        n_frames = len(distances_nm)
        artifact = write_json_artifact(
            ctx.run_dir,
            kind="timeseries",
            producer=self.name,
            relative_path=Path("artifacts") / self.name / "end2end_timeseries.json",
            payload={"distance_nm": distances_nm},
            units="nm",
            meta={"n_frames": n_frames, "selection": params.selection},
        )
        table_artifact = write_csv_artifact(
            ctx.run_dir,
            kind="table",
            producer=self.name,
            relative_path=Path("artifacts") / self.name / "end2end_timeseries.csv",
            header=["frame_index", "distance_nm"],
            rows=[[index, value] for index, value in enumerate(distances_nm)],
            units="nm",
            meta={"n_frames": n_frames, "selection": params.selection},
        )
        plot_artifact = write_figure_artifact(
            ctx.run_dir,
            kind="plot",
            producer=self.name,
            relative_path=Path("artifacts") / self.name / "end2end_timeseries.png",
            figure=_plot_end2end_timeseries(distances_nm),
            meta={"n_frames": n_frames, "selection": params.selection},
        )
        ctx.artifacts.add(artifact)
        ctx.artifacts.add(table_artifact)
        ctx.artifacts.add(plot_artifact)

        input_files = self.describe_inputs(params, strict_hash=ctx.strict_hash)

        metrics: dict[str, Metric] = {
            "distance_mean": Metric(statistics.fmean(distances_nm), unit="nm"),
            "distance_max": Metric(max(distances_nm), unit="nm"),
            "distance_min": Metric(min(distances_nm), unit="nm"),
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
