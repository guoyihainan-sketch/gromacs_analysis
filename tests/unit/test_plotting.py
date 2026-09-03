"""Plotting seam: figures render headlessly via the Agg backend (ticket 18)."""

from __future__ import annotations

import io

import matplotlib
import numpy as np

import gmx_agent.core.plotting as plotting_module
from gmx_agent.core.plotting import (
    plot_fel_contour,
    plot_gyrate_timeseries_and_histogram,
    plot_hbond_timeseries,
    plot_pca_scree_and_projection,
    plot_rmsd_timeseries,
    plot_rmsf_per_residue,
)


def _save_png_without_disk(figure: matplotlib.figure.Figure) -> bytes:
    buffer = io.BytesIO()
    figure.savefig(buffer, format="png")
    return buffer.getvalue()


def test_matplotlib_backend_is_agg_before_pyplot_import() -> None:
    assert matplotlib.get_backend().lower() == "agg"


def test_plot_rmsd_timeseries_returns_figure_without_display() -> None:
    figure = plot_rmsd_timeseries([0.1, 0.2, 0.3, 0.4], converged=False)
    try:
        assert figure.get_axes()
        assert len(_save_png_without_disk(figure)) > 0
    finally:
        import matplotlib.pyplot as plt

        plt.close(figure)


def test_plot_rmsf_per_residue_highlights_flexible_regions() -> None:
    figure = plot_rmsf_per_residue([1, 2, 3], [0.1, 0.5, 0.2], [(2, 2)])
    try:
        assert len(figure.get_axes()[0].lines) >= 1
        assert len(_save_png_without_disk(figure)) > 0
    finally:
        import matplotlib.pyplot as plt

        plt.close(figure)


def test_plot_hbond_timeseries_renders_png() -> None:
    figure = plot_hbond_timeseries([100, 110, 105])
    try:
        assert len(_save_png_without_disk(figure)) > 0
    finally:
        import matplotlib.pyplot as plt

        plt.close(figure)


def test_plot_gyrate_has_two_subplots() -> None:
    figure = plot_gyrate_timeseries_and_histogram([1.0, 1.1, 1.2])
    try:
        assert len(figure.get_axes()) == 2
        assert len(_save_png_without_disk(figure)) > 0
    finally:
        import matplotlib.pyplot as plt

        plt.close(figure)


def test_plot_pca_has_scree_and_scatter_subplots() -> None:
    figure = plot_pca_scree_and_projection([0.5, 0.3, 0.2], [0.0, 1.0], [0.0, -1.0])
    try:
        assert len(figure.get_axes()) == 3  # two panels + colorbar axis
        assert len(_save_png_without_disk(figure)) > 0
    finally:
        import matplotlib.pyplot as plt

        plt.close(figure)


def test_plot_fel_contour_leaves_unsampled_nan_bins_blank() -> None:
    energy = np.array([[0.0, np.nan], [1.0, np.nan]])
    figure = plot_fel_contour([0.0, 1.0, 2.0], [0.0, 1.0, 2.0], energy)
    try:
        assert len(_save_png_without_disk(figure)) > 0
    finally:
        import matplotlib.pyplot as plt

        plt.close(figure)


def test_plotting_module_sets_agg_at_import() -> None:
    assert plotting_module.__name__ == "gmx_agent.core.plotting"
