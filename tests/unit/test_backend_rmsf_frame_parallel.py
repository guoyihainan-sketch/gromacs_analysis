"""compute_rmsf accepts the shared frame_parallel seam as a no-op on MDA."""

from __future__ import annotations

from pathlib import Path

from MDAnalysis.tests.datafiles import DCD, PSF

from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend


def test_mdanalysis_compute_rmsf_frame_parallel_is_a_noop() -> None:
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
    assert result.warnings == ()
