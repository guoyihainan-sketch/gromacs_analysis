"""MDAnalysisBackend frame-parallel execution path: spy on analysis.run()."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend, _analysis_run_kwargs


@pytest.fixture
def demo_paths() -> tuple[Path, Path]:
    from MDAnalysis.tests.datafiles import DCD, PSF

    return Path(PSF), Path(DCD)


def _spy_run(monkeypatch: pytest.MonkeyPatch, target: str, captured: list[dict[str, Any]]) -> None:
    import importlib

    module_path, class_name = target.rsplit(".", 1)
    module = importlib.import_module(module_path)
    cls = getattr(module, class_name)
    original_run = cls.run

    def _wrapped(self: Any, *args: Any, **kwargs: Any) -> Any:
        captured.append(dict(kwargs))
        return original_run(self, *args, **kwargs)

    monkeypatch.setattr(cls, "run", _wrapped)


def test_compute_rmsd_passes_multiprocessing_backend_when_frame_parallel(
    monkeypatch: pytest.MonkeyPatch, demo_paths: tuple[Path, Path]
) -> None:
    captured: list[dict[str, Any]] = []
    _spy_run(monkeypatch, "MDAnalysis.analysis.rms.RMSD", captured)
    topology, trajectory = demo_paths

    backend = MDAnalysisBackend()
    backend.compute_rmsd(
        topology=topology,
        trajectory=trajectory,
        selection="protein and name CA",
        frame_parallel=True,
    )

    assert captured
    assert captured[-1]["backend"] == "multiprocessing"


def test_compute_hbonds_passes_multiprocessing_backend_when_frame_parallel(
    monkeypatch: pytest.MonkeyPatch, demo_paths: tuple[Path, Path]
) -> None:
    captured: list[dict[str, Any]] = []
    _spy_run(
        monkeypatch,
        "MDAnalysis.analysis.hydrogenbonds.HydrogenBondAnalysis",
        captured,
    )
    topology, trajectory = demo_paths

    backend = MDAnalysisBackend()
    backend.compute_hbonds(
        topology=topology,
        trajectory=trajectory,
        frame_parallel=True,
    )

    assert captured
    assert captured[-1]["backend"] == "multiprocessing"


def test_compute_gyrate_passes_multiprocessing_backend_when_frame_parallel(
    monkeypatch: pytest.MonkeyPatch, demo_paths: tuple[Path, Path]
) -> None:
    captured: list[dict[str, Any]] = []
    _spy_run(monkeypatch, "gmx_agent.backends.gyrate_analysis.GyrateAnalysis", captured)
    topology, trajectory = demo_paths

    backend = MDAnalysisBackend()
    backend.compute_gyrate(
        topology=topology,
        trajectory=trajectory,
        selection="protein and name CA",
        frame_parallel=True,
    )

    assert captured
    assert captured[-1]["backend"] == "multiprocessing"


def test_compute_rmsd_uses_serial_backend_by_default(
    monkeypatch: pytest.MonkeyPatch, demo_paths: tuple[Path, Path]
) -> None:
    captured: list[dict[str, Any]] = []
    _spy_run(monkeypatch, "MDAnalysis.analysis.rms.RMSD", captured)
    topology, trajectory = demo_paths

    backend = MDAnalysisBackend()
    backend.compute_rmsd(
        topology=topology,
        trajectory=trajectory,
        selection="protein and name CA",
    )

    assert captured
    assert captured[-1]["backend"] == "serial"


def test_analysis_run_kwargs_defaults_n_workers_when_frame_parallel_and_unset() -> None:
    kwargs = _analysis_run_kwargs(frame_parallel=True, n_workers=None)
    expected = os.cpu_count() or 1
    assert kwargs["n_workers"] == expected
    assert isinstance(kwargs["n_workers"], int)
    assert kwargs["n_workers"] >= 1


def test_analysis_run_kwargs_preserves_explicit_n_workers() -> None:
    kwargs = _analysis_run_kwargs(frame_parallel=True, n_workers=3)
    assert kwargs["n_workers"] == 3


def test_analysis_run_kwargs_serial_does_not_set_n_workers() -> None:
    kwargs = _analysis_run_kwargs(frame_parallel=False, n_workers=None)
    assert "n_workers" not in kwargs
