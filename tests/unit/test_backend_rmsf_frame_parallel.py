"""compute_rmsf must accept the shared frame_parallel seam and warn on MDA."""

from __future__ import annotations

from pathlib import Path

from MDAnalysis.tests.datafiles import DCD, PSF

from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend


def test_mdanalysis_compute_rmsf_warns_when_frame_parallel_requested() -> None:
    backend = MDAnalysisBackend()
    result = backend.compute_rmsf(
        Path(PSF),
        Path(DCD),
        "protein and name CA",
        frame_parallel=True,
        n_workers=2,
    )

    assert result.resids
    assert result.rmsf_nm
    assert any(
        "frame" in warning.lower() and "parallel" in warning.lower() for warning in result.warnings
    )
