"""Plotting seam: figures render headlessly via the Agg backend (ticket 18)."""

from __future__ import annotations

import io
import subprocess
import sys
from collections.abc import Callable
from typing import Any

import matplotlib
import matplotlib.axes
import matplotlib.patches
import numpy as np
import pytest
from matplotlib.collections import QuadMesh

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


def _mesh_z_from_contour_or_pcolormesh_call(
    args: tuple[Any, ...], kwargs: dict[str, Any]
) -> np.ndarray | None:
    if len(args) >= 3:
        return np.asarray(args[2], dtype=float)
    if len(args) == 1:
        return np.asarray(args[0], dtype=float)
    for key in ("Z", "C"):
        if key in kwargs:
            return np.asarray(kwargs[key], dtype=float)
    return None


def _record_plotted_z(monkeypatch: pytest.MonkeyPatch) -> list[np.ndarray]:
    """Capture the Z/C array actually handed to contourf or pcolormesh."""
    recorded: list[np.ndarray] = []

    def _wrap(original: Callable[..., Any]) -> Callable[..., Any]:
        def _spy(self: Any, *args: Any, **kwargs: Any) -> Any:
            mesh = _mesh_z_from_contour_or_pcolormesh_call(args, kwargs)
            if mesh is not None:
                recorded.append(mesh)
            return original(self, *args, **kwargs)

        return _spy

    monkeypatch.setattr(matplotlib.axes.Axes, "contourf", _wrap(matplotlib.axes.Axes.contourf))
    monkeypatch.setattr(matplotlib.axes.Axes, "pcolormesh", _wrap(matplotlib.axes.Axes.pcolormesh))
    return recorded


def _z_from_quadmesh(figure: matplotlib.figure.Figure) -> np.ndarray | None:
    for artist in (*figure.axes[0].collections, *figure.axes[0].get_children()):
        if isinstance(artist, QuadMesh):
            return np.asarray(artist.get_array(), dtype=float)
    return None


def test_plotting_module_forces_agg_even_when_display_is_set() -> None:
    """Would pass on any headless box if we only read get_backend() here.

    A child with a non-empty DISPLAY still has to land on Agg because
    plotting.py calls matplotlib.use('Agg') before importing pyplot.
    """
    script = (
        "import os\n"
        "os.environ['DISPLAY'] = ':99'\n"
        "import matplotlib\n"
        "from gmx_agent.core import plotting\n"
        "assert matplotlib.get_backend().lower() == 'agg'\n"
        "assert hasattr(plotting, 'plot_rmsd_timeseries')\n"
        "assert hasattr(plotting, 'plot_fel_contour')\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_plot_rmsd_timeseries_returns_figure_without_display() -> None:
    figure = plot_rmsd_timeseries([0.1, 0.2, 0.3, 0.4], converged=False)
    try:
        assert figure.get_axes()
        assert len(_save_png_without_disk(figure)) > 0
    finally:
        import matplotlib.pyplot as plt

        plt.close(figure)


def test_plot_rmsf_per_residue_highlights_flexible_regions() -> None:
    figure = plot_rmsf_per_residue([1, 2, 3], [0.1, 0.5, 0.2], [(2, 3)])
    try:
        axis = figure.get_axes()[0]
        highlights = [
            patch
            for patch in axis.patches
            if isinstance(patch, matplotlib.patches.Rectangle) and patch.get_x() == 2
        ]
        assert highlights, "flexible-region axvspan artists missing"
        assert highlights[0].get_width() == 1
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


def test_plot_fel_contour_leaves_unsampled_nan_bins_blank(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """NaN bins must still be NaN in the array passed to contourf/pcolormesh.

    Pixel sampling at mesh corners hits axis ink, not viridis cells. Filling
    those NaNs with 0 or 1, or replacing the grid with zeros, must fail.
    """
    recorded = _record_plotted_z(monkeypatch)
    energy = np.array(
        [
            [0.0, 1.0, np.nan, np.nan],
            [0.5, 1.5, np.nan, np.nan],
            [1.0, 2.0, np.nan, np.nan],
            [1.5, 2.5, np.nan, np.nan],
        ]
    )
    figure = plot_fel_contour(
        [0.0, 1.0, 2.0, 3.0, 4.0],
        [0.0, 1.0, 2.0, 3.0, 4.0],
        energy,
    )
    try:
        expected = np.asarray(energy.T, dtype=float)
        candidates = [np.asarray(z, dtype=float) for z in recorded]
        if not candidates:
            mesh = _z_from_quadmesh(figure)
            if mesh is not None:
                candidates = [mesh]
        matches = [z for z in candidates if z.shape == expected.shape]
        assert matches, (
            "plot_fel_contour never passed the energy grid to contourf or pcolormesh; "
            f"saw shapes {[z.shape for z in candidates]}"
        )
        plotted = matches[0]
        sampled = np.isfinite(expected)
        unsampled = np.isnan(expected)
        assert sampled.any() and unsampled.any()
        assert np.isnan(plotted[unsampled]).all(), (
            "unsampled nan bins were filled with a data value before contour/pcolormesh"
        )
        assert np.isfinite(plotted[sampled]).all()
        assert not np.array_equal(plotted, np.nan_to_num(expected, nan=0.0))
        assert not np.array_equal(plotted, np.nan_to_num(expected, nan=1.0))
        assert not np.array_equal(plotted, np.zeros_like(expected))
    finally:
        import matplotlib.pyplot as plt

        plt.close(figure)
