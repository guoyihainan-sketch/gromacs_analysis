"""Free-energy landscape skill: 2D histogram of PC1/PC2 projections with
Boltzmann free energies and connected-component basin labels.

Consumes the `pca_projection` artifact from the `pca` skill; does not touch
the backend directly.
"""

from __future__ import annotations

import json
import math
from typing import Any

import numpy as np
from pydantic import Field
from scipy import ndimage  # type: ignore[import-untyped]

from gmx_agent.core.artifact import Artifact
from gmx_agent.core.errors import InternalError, UserInputError
from gmx_agent.core.plotting import plot_fel_contour
from gmx_agent.core.skill import Metric, MetricKind, Skill, SkillContext
from gmx_agent.skills.base import TrajectorySkill
from gmx_agent.skills.params import TrajectoryInputParams, select_absolute_frames
from gmx_agent.skills.registry import register

# CODATA 2019 SI-exact molar gas constant expressed in kJ/(mol·K).
MOLAR_GAS_CONSTANT_KJ = 8.314462618e-3
_MIN_AUTO_BINS = 10
_MAX_AUTO_BINS = 60
# Warn when the mean occupancy would fall below one count per ten cells.
_UNDERSAMPLE_CELL_FACTOR = 10


class FelParams(TrajectoryInputParams):
    bins: int | None = Field(
        default=None,
        ge=2,
        description="Equal-width bins per PC axis. Default: auto.",
    )
    temperature_k: float = Field(
        default=300.0,
        gt=0.0,
        description="Kelvin for F = -RT ln(p/p_max). Default: 300.",
    )
    above_minimum_kj_mol: float | None = Field(
        default=None,
        ge=0.0,
        description="Basin cutoff above the minimum, kJ/mol. Default: 2 RT.",
    )


def default_fel_bins(n_frames: int) -> int:
    """Per-axis histogram bins from sample size: clamp(int(sqrt(n)/2), 10, 60)."""
    raw = int(math.sqrt(max(n_frames, 0)) / 2)
    return min(_MAX_AUTO_BINS, max(_MIN_AUTO_BINS, raw))


def _fel_sampling_warnings(n_frames: int, bins: int, *, bins_were_auto: bool) -> list[str]:
    warnings: list[str] = []
    raw_auto = int(math.sqrt(max(n_frames, 0)) / 2)
    if bins_were_auto and raw_auto < _MIN_AUTO_BINS:
        warnings.append(
            f"Undersampled free-energy histogram: {n_frames} frames clamped auto "
            f"bins to {_MIN_AUTO_BINS} (raw int(sqrt(n_frames)/2)={raw_auto}). "
            "Basin counts may reflect isolated frames rather than minima."
        )
    min_frames = bins * bins / _UNDERSAMPLE_CELL_FACTOR
    if n_frames < min_frames:
        warnings.append(
            f"Undersampled free-energy histogram: {n_frames} frames on a "
            f"{bins}×{bins} grid (need at least {int(min_frames)} frames for "
            f"~{_UNDERSAMPLE_CELL_FACTOR} counts per cell on average). "
            "Basin counts may reflect isolated frames rather than minima."
        )
    return warnings


def find_free_energy_basins(
    energy_kj_mol: np.ndarray, *, above_minimum_kj_mol: float
) -> tuple[np.ndarray, int]:
    """Connected components within `above_minimum_kj_mol` of the global minimum.

    Returns (labels, n_basins); labels is same shape as energy_kj_mol,
    0 = background/unsampled/high-energy, 1..n_basins = basin id.
    Uses scipy.ndimage.label on the finite mask
    energy_kj_mol <= nanmin(energy_kj_mol) + above_minimum_kj_mol.
    """
    minimum = float(np.nanmin(energy_kj_mol))
    mask = energy_kj_mol <= minimum + above_minimum_kj_mol
    labels, n_basins = ndimage.label(mask)
    return labels, int(n_basins)


def _nan_to_none(value: Any) -> Any:
    if isinstance(value, float) and np.isnan(value):
        return None
    if isinstance(value, list):
        return [_nan_to_none(item) for item in value]
    return value


@register
class FelSkill(TrajectorySkill[FelParams]):
    name = "fel"
    description = "Free-energy landscape from PCA projections with basin detection on a 2D grid."
    requires = ("pca",)
    produces = ("free_energy_grid", "table", "plot")
    Params = FelParams
    # Pure-numpy histogram/Boltzmann relation over the whole PC1/PC2
    # projection at once -- there is no per-frame work to split across
    # workers, so this is serial-only, same as pca/rmsf (the support
    # matrix and guard test require every registered skill to declare this).
    supports_frame_parallel = False
    frame_parallel_unsupported_reason = (
        "fel does not support frame-level parallel execution: the free-energy grid "
        "is a single histogram over the whole projection, so this run proceeds serially."
    )
    # See `Skill.calls_backend`: fel only reads pca's already-computed
    # projection artifact (`requires`) and does its own pure-numpy histogram
    # work -- it never calls `ctx.backend.compute_*`.
    calls_backend = False
    pbc_check_inputs = Skill.pbc_check_inputs

    def _compute(
        self, ctx: SkillContext, params: FelParams
    ) -> tuple[list[Artifact], dict[str, Metric], list[str]]:
        try:
            projection_artifact = ctx.artifacts.get("pca_projection", producer="pca")
        except InternalError as exc:
            raise UserInputError(
                "fel requires the 'pca_projection' artifact from the pca skill. "
                "Run `gmxa run pca` first (or invoke `gmxa run fel` through the CLI, "
                "which runs pca automatically as a declared dependency)."
            ) from exc

        payload = json.loads((ctx.run_dir / projection_artifact.path).read_text(encoding="utf-8"))
        projection_nm = payload["projection_nm"]
        if "pc2" not in projection_nm:
            raise UserInputError(
                "fel requires a two-dimensional PCA projection, but the 'pca_projection' "
                "artifact only has one component. Re-run pca with --n-components >= 2."
            )
        pc1 = list(projection_nm["pc1"])
        pc2 = list(projection_nm["pc2"])
        raw_index = payload.get("frame_index")
        if isinstance(raw_index, list):
            frame_index = [int(value) for value in raw_index]
        else:
            frame_index = list(range(len(pc1)))
        if len(frame_index) != len(pc1):
            frame_index = list(range(len(pc1)))
        kept = select_absolute_frames(
            frame_index, start=params.start, stop=params.stop, stride=params.stride
        )
        pc1 = [pc1[index] for index in kept]
        pc2 = [pc2[index] for index in kept]
        n_frames = len(pc1)
        bins = params.bins if params.bins is not None else default_fel_bins(n_frames)
        sampling_warnings = _fel_sampling_warnings(
            n_frames, bins, bins_were_auto=params.bins is None
        )

        counts, pc1_edges, pc2_edges = np.histogram2d(pc1, pc2, bins=bins)
        counts = counts.astype(np.float64)
        with np.errstate(divide="ignore", invalid="ignore"):
            normalized = np.where(counts > 0, counts / counts.max(), np.nan)
            energy_kj_mol = -MOLAR_GAS_CONSTANT_KJ * params.temperature_k * np.log(normalized)
        # F = -RT ln(p/p_max) is already >= 0; clip signed-zero / underflow.

        energy_kj_mol = np.clip(energy_kj_mol, 0.0, None)

        above_minimum_kj_mol = (
            params.above_minimum_kj_mol
            if params.above_minimum_kj_mol is not None
            else 2.0 * MOLAR_GAS_CONSTANT_KJ * params.temperature_k
        )
        basin_labels, n_basins = find_free_energy_basins(
            energy_kj_mol, above_minimum_kj_mol=above_minimum_kj_mol
        )

        table_rows: list[list[Any]] = []
        pc1_centers = 0.5 * (pc1_edges[:-1] + pc1_edges[1:])
        pc2_centers = 0.5 * (pc2_edges[:-1] + pc2_edges[1:])
        # np.histogram2d's first axis is the first argument's axis, so
        # energy_kj_mol is indexed [pc1][pc2] -- the same order the JSON grid
        # and the contour plot use.
        for pc1_index, pc1_center in enumerate(pc1_centers):
            for pc2_index, pc2_center in enumerate(pc2_centers):
                energy_value = energy_kj_mol[pc1_index, pc2_index]
                if np.isnan(energy_value):
                    continue
                table_rows.append([float(pc1_center), float(pc2_center), float(energy_value)])
        max_energy = float(np.nanmax(energy_kj_mol))
        metrics = {
            "n_basins": Metric(float(n_basins), kind=MetricKind.COUNT),
            "n_frames": Metric(float(n_frames), kind=MetricKind.COUNT),
            "max_free_energy_kj_mol": Metric(max_energy, unit="kJ/mol"),
        }
        figure = plot_fel_contour(pc1_edges, pc2_edges, energy_kj_mol)
        artifacts = [
            self.emit_json(
                ctx,
                payload={
                    "pc1_bin_edges": pc1_edges.tolist(),
                    "pc2_bin_edges": pc2_edges.tolist(),
                    "free_energy_kj_mol": _nan_to_none(energy_kj_mol.tolist()),
                    "basin_labels": basin_labels.tolist(),
                    "n_basins": n_basins,
                },
                filename="free_energy_grid.json",
                kind="free_energy_grid",
                units="kJ/mol",
                meta={
                    "bins": bins,
                    "temperature_k": params.temperature_k,
                    "n_frames": n_frames,
                },
            ),
            self.emit_table(
                ctx,
                header=["pc1_nm", "pc2_nm", "free_energy_kj_mol"],
                rows=table_rows,
                filename="free_energy_grid.csv",
                units="kJ/mol",
                meta={"bins": bins, "temperature_k": params.temperature_k},
            ),
            self.emit_plot(
                ctx,
                figure=figure,
                filename="free_energy_landscape.png",
                units="kJ/mol",
                meta={"bins": bins, "n_basins": n_basins},
            ),
        ]
        return artifacts, metrics, sampling_warnings
