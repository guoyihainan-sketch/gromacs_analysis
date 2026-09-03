"""Free-energy landscape skill: 2D histogram of PC1/PC2 projections with
Boltzmann free energies and connected-component basin labels.

Consumes the `pca_projection` artifact from the `pca` skill; does not touch
the backend directly.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import numpy as np
from pydantic import BaseModel, Field
from scipy import ndimage  # type: ignore[import-untyped]

from gmx_agent.core.artifact import (
    InputFile,
    describe_input_file,
    write_csv_artifact,
    write_figure_artifact,
    write_json_artifact,
)
from gmx_agent.core.errors import InternalError, UserInputError
from gmx_agent.core.plotting import plot_fel_contour
from gmx_agent.core.skill import Metric, MetricKind, Skill, SkillContext, SkillResult, SkillStatus
from gmx_agent.skills.registry import register

# CODATA 2019 SI-exact molar gas constant expressed in kJ/(mol·K).
MOLAR_GAS_CONSTANT_KJ = 8.314462618e-3


class FelParams(BaseModel):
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
            "MDAnalysis atom selection string used to fit PCA and project coordinates. "
            "Default: 'protein and name CA', matching the rmsd/rmsf alpha-carbon "
            "convention on the bundled demo trajectory."
        ),
    )
    bins: int = Field(
        default=100,
        ge=2,
        description=(
            "Number of equal-width bins per PC axis for the 2D occupancy histogram "
            "that defines the free-energy grid. Default: 100."
        ),
    )
    temperature_k: float = Field(
        default=300.0,
        gt=0.0,
        description=(
            "Temperature in Kelvin used in the Boltzmann free-energy relation "
            "F = -R T ln(p/p_max). Default: 300.0 K (room temperature)."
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


def _resolve_input_paths(params: FelParams) -> tuple[Path, Path]:
    if params.demo:
        return _resolve_demo_files()
    if params.trajectory is None or params.topology is None:
        raise UserInputError("Both --trajectory and --topology are required unless --demo is set.")
    topology, trajectory = params.topology, params.trajectory
    _require_existing_trajectory_files(topology, trajectory)
    return topology, trajectory


def find_free_energy_basins(
    energy_kj_mol: np.ndarray, *, relative_threshold: float = 0.5
) -> tuple[np.ndarray, int]:
    """Connected components of low-energy bins. Returns (labels, n_basins);
    labels is same shape as energy_kj_mol, 0 = background/unsampled/high-energy,
    1..n_basins = basin id. Uses scipy.ndimage.label on the mask
    energy_kj_mol <= relative_threshold * nanmax(energy_kj_mol) (finite values only).
    """
    threshold = relative_threshold * float(np.nanmax(energy_kj_mol))
    mask = energy_kj_mol <= threshold
    labels, n_basins = ndimage.label(mask)
    return labels, int(n_basins)


def _nan_to_none(value: Any) -> Any:
    if isinstance(value, float) and np.isnan(value):
        return None
    if isinstance(value, list):
        return [_nan_to_none(item) for item in value]
    return value


@register
class FelSkill(Skill[FelParams]):
    name = "fel"
    description = "Free-energy landscape from PCA projections with basin detection on a 2D grid."
    requires = ("pca",)
    produces = ("free_energy_grid", "table", "plot")
    Params = FelParams
    # Pure-numpy histogram/Boltzmann relation over the whole PC1/PC2
    # projection at once -- there is no per-frame work to split across
    # workers, so this is serial-only, same as pca/rmsf (ticket 16's support
    # matrix and guard test require every registered skill to declare this).
    supports_frame_parallel = False
    # See `Skill.calls_backend`: fel only reads pca's already-computed
    # projection artifact (`requires`) and does its own pure-numpy histogram
    # work -- it never calls `ctx.backend.compute_*`.
    calls_backend = False

    def describe_inputs(self, params: FelParams, *, strict_hash: bool = False) -> list[InputFile]:
        topology, trajectory = _resolve_input_paths(params)
        return [
            describe_input_file(topology, strict_hash=strict_hash),
            describe_input_file(trajectory, strict_hash=strict_hash),
        ]

    def run(self, ctx: SkillContext, params: FelParams) -> SkillResult:
        start = time.monotonic()
        try:
            projection_artifact = ctx.artifacts.get("pca_projection", producer="pca")
        except InternalError as exc:
            raise UserInputError(
                "fel requires the 'pca_projection' artifact from the pca skill. "
                "Run `gmxa run pca` first (or invoke `gmxa run fel` through the CLI, "
                "which runs pca automatically as a declared dependency)."
            ) from exc

        payload = json.loads((ctx.run_dir / projection_artifact.path).read_text())
        pc1 = payload["projection_nm"]["pc1"]
        pc2 = payload["projection_nm"]["pc2"]
        n_frames = len(pc1)

        counts, pc1_edges, pc2_edges = np.histogram2d(pc1, pc2, bins=params.bins)
        counts = counts.astype(np.float64)
        with np.errstate(divide="ignore", invalid="ignore"):
            normalized = np.where(counts > 0, counts / counts.max(), np.nan)
            energy_kj_mol = -MOLAR_GAS_CONSTANT_KJ * params.temperature_k * np.log(normalized)
        energy_kj_mol -= np.nanmin(energy_kj_mol)

        basin_labels, n_basins = find_free_energy_basins(energy_kj_mol)

        grid_artifact = write_json_artifact(
            ctx.run_dir,
            kind="free_energy_grid",
            producer=self.name,
            relative_path=Path("artifacts") / self.name / "free_energy_grid.json",
            payload={
                "pc1_bin_edges": pc1_edges.tolist(),
                "pc2_bin_edges": pc2_edges.tolist(),
                "free_energy_kj_mol": _nan_to_none(energy_kj_mol.tolist()),
                "basin_labels": basin_labels.tolist(),
                "n_basins": n_basins,
            },
            units="kJ/mol",
            meta={
                "bins": params.bins,
                "temperature_k": params.temperature_k,
                "n_frames": n_frames,
            },
        )
        ctx.artifacts.add(grid_artifact)
        table_rows: list[list[Any]] = []
        pc1_centers = 0.5 * (pc1_edges[:-1] + pc1_edges[1:])
        pc2_centers = 0.5 * (pc2_edges[:-1] + pc2_edges[1:])
        for row_index, pc2_center in enumerate(pc2_centers):
            for col_index, pc1_center in enumerate(pc1_centers):
                energy_value = energy_kj_mol[row_index, col_index]
                if np.isnan(energy_value):
                    continue
                table_rows.append([float(pc1_center), float(pc2_center), float(energy_value)])
        table_artifact = write_csv_artifact(
            ctx.run_dir,
            kind="table",
            producer=self.name,
            relative_path=Path("artifacts") / self.name / "free_energy_grid.csv",
            header=["pc1_nm", "pc2_nm", "free_energy_kj_mol"],
            rows=table_rows,
            units="kJ/mol",
            meta={"bins": params.bins, "temperature_k": params.temperature_k},
        )
        plot_artifact = write_figure_artifact(
            ctx.run_dir,
            kind="plot",
            producer=self.name,
            relative_path=Path("artifacts") / self.name / "free_energy_landscape.png",
            figure=plot_fel_contour(pc1_edges, pc2_edges, energy_kj_mol),
            units="kJ/mol",
            meta={"bins": params.bins, "n_basins": n_basins},
        )
        ctx.artifacts.add(table_artifact)
        ctx.artifacts.add(plot_artifact)

        input_files = self.describe_inputs(params, strict_hash=ctx.strict_hash)
        min_energy = float(np.nanmin(energy_kj_mol))
        max_energy = float(np.nanmax(energy_kj_mol))

        return SkillResult(
            skill=self.name,
            status=SkillStatus.OK,
            metrics={
                "n_basins": Metric(float(n_basins), kind=MetricKind.COUNT),
                "n_frames": Metric(float(n_frames), kind=MetricKind.COUNT),
                "min_free_energy_kj_mol": Metric(min_energy, unit="kJ/mol"),
                "max_free_energy_kj_mol": Metric(max_energy, unit="kJ/mol"),
            },
            duration_s=time.monotonic() - start,
            backend_used=ctx.backend.name,
            cache_hit=False,
            artifacts=[grid_artifact, table_artifact, plot_artifact],
            input_files=input_files,
        )
