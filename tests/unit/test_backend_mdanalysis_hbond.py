"""MDAnalysisBackend.compute_hbonds seam: hydrogen-bond counts and pair ranking."""

from pathlib import Path

import pytest

from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend

pytest.importorskip("MDAnalysisTests")


def test_compute_hbonds_returns_positive_counts_and_ranked_pairs() -> None:
    from MDAnalysis.tests.datafiles import DCD, PSF

    backend = MDAnalysisBackend()

    result = backend.compute_hbonds(
        topology=Path(PSF),
        trajectory=Path(DCD),
        distance_cutoff_nm=0.3,
        angle_cutoff_deg=150.0,
        top_n_pairs=5,
    )

    assert len(result.hbond_count) == 98
    assert all(count > 0 for count in result.hbond_count)
    assert 80 < result.hbond_count[0] < 150
    assert len(result.top_pairs) == 5
    assert result.top_pairs[0].occurrence_count >= result.top_pairs[-1].occurrence_count
