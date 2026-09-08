"""Non-interactive plotting helpers for analysis skills (ticket 18).

Each function builds a ``matplotlib.figure.Figure``; callers persist it via
``write_figure_artifact``. The Agg backend is set before any pyplot import so
plots render in headless CI without a DISPLAY.
"""

from __future__ import annotations

import matplotlib

matplotlib.use("Agg")

from collections.abc import Sequence

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.figure import Figure


def plot_rmsd_timeseries(rmsd_nm: list[float], *, converged: bool) -> Figure:
    n_frames = len(rmsd_nm)
    frame_index = list(range(n_frames))
    tail_start = n_frames // 2

    figure, axis = plt.subplots(figsize=(8, 4))
    if tail_start < n_frames:
        axis.axvspan(tail_start, n_frames - 1, alpha=0.2, color="green" if converged else "orange")
    axis.plot(frame_index, rmsd_nm, color="steelblue", linewidth=1.0)
    axis.set_xlabel("frame_index")
    axis.set_ylabel("rmsd (nm)")
    axis.set_title("RMSD time series (shaded: convergence-assessment tail)")
    figure.tight_layout()
    return figure


def plot_rmsf_per_residue(
    resids: Sequence[int],
    rmsf_nm: Sequence[float],
    flexible_regions: Sequence[tuple[int, int]],
) -> Figure:
    figure, axis = plt.subplots(figsize=(10, 4))
    axis.plot(resids, rmsf_nm, color="steelblue", linewidth=1.0)
    for start, end in flexible_regions:
        axis.axvspan(start, end, alpha=0.25, color="coral")
    axis.set_xlabel("resid")
    axis.set_ylabel("rmsf (nm)")
    axis.set_title("Per-residue RMSF (shaded: flexible regions)")
    figure.tight_layout()
    return figure


def plot_hbond_timeseries(hbond_count: list[int]) -> Figure:
    frame_index = list(range(len(hbond_count)))
    figure, axis = plt.subplots(figsize=(8, 4))
    axis.plot(frame_index, hbond_count, color="steelblue", linewidth=1.0)
    axis.set_xlabel("frame_index")
    axis.set_ylabel("hbond_count")
    axis.set_title("Hydrogen-bond count per frame")
    figure.tight_layout()
    return figure


def plot_gyrate_timeseries_and_histogram(gyrate_nm: list[float]) -> Figure:
    figure, (axis_ts, axis_hist) = plt.subplots(1, 2, figsize=(10, 4))
    frame_index = list(range(len(gyrate_nm)))
    axis_ts.plot(frame_index, gyrate_nm, color="steelblue", linewidth=1.0)
    axis_ts.set_xlabel("frame_index")
    axis_ts.set_ylabel("gyrate (nm)")
    axis_ts.set_title("Radius of gyration")

    axis_hist.hist(
        gyrate_nm, bins=min(30, max(5, len(gyrate_nm) // 5)), color="steelblue", edgecolor="white"
    )
    axis_hist.set_xlabel("gyrate (nm)")
    axis_hist.set_ylabel("count")
    axis_hist.set_title("Rg distribution")

    figure.tight_layout()
    return figure


def plot_end2end_timeseries(distance_nm: list[float]) -> Figure:
    frame_index = list(range(len(distance_nm)))
    figure, axis = plt.subplots(figsize=(8, 4))
    axis.plot(frame_index, distance_nm, color="steelblue", linewidth=1.0)
    axis.set_xlabel("frame_index")
    axis.set_ylabel("distance (nm)")
    axis.set_title("End-to-end distance time series")
    figure.tight_layout()
    return figure


def plot_pca_scree_and_projection(
    variance_fraction: list[float],
    pc1_nm: list[float],
    pc2_nm: list[float],
) -> Figure:
    component_index = list(range(1, len(variance_fraction) + 1))
    figure, (axis_scree, axis_scatter) = plt.subplots(1, 2, figsize=(10, 4))

    axis_scree.bar(component_index, variance_fraction, color="steelblue")
    axis_scree.set_xlabel("component_index")
    axis_scree.set_ylabel("variance_fraction")
    axis_scree.set_title("PCA scree plot")

    scatter = axis_scatter.scatter(pc1_nm, pc2_nm, c=list(range(len(pc1_nm))), cmap="viridis", s=8)
    axis_scatter.set_xlabel("pc1 (nm)")
    axis_scatter.set_ylabel("pc2 (nm)")
    axis_scatter.set_title("PC1 vs PC2 projection")
    figure.colorbar(scatter, ax=axis_scatter, label="frame_index")

    figure.tight_layout()
    return figure


def plot_fel_contour(
    pc1_bin_edges: Sequence[float],
    pc2_bin_edges: Sequence[float],
    free_energy_kj_mol: np.ndarray,
) -> Figure:
    figure, axis = plt.subplots(figsize=(6, 5))
    pc1_centers = 0.5 * (np.asarray(pc1_bin_edges[:-1]) + np.asarray(pc1_bin_edges[1:]))
    pc2_centers = 0.5 * (np.asarray(pc2_bin_edges[:-1]) + np.asarray(pc2_bin_edges[1:]))
    mesh_x, mesh_y = np.meshgrid(pc1_centers, pc2_centers)
    contour = axis.contourf(mesh_x, mesh_y, free_energy_kj_mol.T, levels=20, cmap="viridis")
    figure.colorbar(contour, ax=axis, label="free_energy (kJ/mol)")
    axis.set_xlabel("pc1 (nm)")
    axis.set_ylabel("pc2 (nm)")
    axis.set_title("Free-energy landscape")
    figure.tight_layout()
    return figure


__all__ = [
    "plot_end2end_timeseries",
    "plot_fel_contour",
    "plot_gyrate_timeseries_and_histogram",
    "plot_hbond_timeseries",
    "plot_pca_scree_and_projection",
    "plot_rmsd_timeseries",
    "plot_rmsf_per_residue",
]
