"""Backend ABC: check_pbc is mandatory so a no-op cannot silently skip warnings."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from gmx_agent.backends.base import (
    Backend,
    GyrateBackendResult,
    HbondBackendResult,
    RmsdBackendResult,
    RmsfBackendResult,
)


class _ComputeOnlyBackend(Backend):
    name = "compute_only"
    capabilities = frozenset()

    def compute_rmsd(
        self,
        topology: Path,
        trajectory: Path,
        selection: str,
        *,
        frame_parallel: bool = False,
        n_workers: int | None = None,
        ref_frame: int = 0,
        start: int | None = None,
        stop: int | None = None,
        stride: int = 1,
    ) -> RmsdBackendResult:
        return RmsdBackendResult(rmsd_nm=[])

    def compute_rmsf(
        self,
        topology: Path,
        trajectory: Path,
        selection: str,
        *,
        frame_parallel: bool = False,
        n_workers: int | None = None,
        start: int | None = None,
        stop: int | None = None,
        stride: int = 1,
    ) -> RmsfBackendResult:
        return RmsfBackendResult(resids=[], rmsf_nm=[])

    def compute_hbonds(
        self,
        topology: Path,
        trajectory: Path,
        *,
        selection: str = "all",
        distance_cutoff_nm: float = 0.3,
        angle_cutoff_deg: float = 150.0,
        top_n_pairs: int = 5,
        frame_parallel: bool = False,
        n_workers: int | None = None,
        start: int | None = None,
        stop: int | None = None,
        stride: int = 1,
    ) -> HbondBackendResult:
        return HbondBackendResult(hbond_count=[], top_pairs=())

    def compute_gyrate(
        self,
        topology: Path,
        trajectory: Path,
        selection: str,
        *,
        frame_parallel: bool = False,
        n_workers: int | None = None,
        start: int | None = None,
        stop: int | None = None,
        stride: int = 1,
    ) -> GyrateBackendResult:
        return GyrateBackendResult(gyrate_nm=[], axis1_nm=[], axis2_nm=[], axis3_nm=[])


def test_backend_subclass_without_check_pbc_cannot_be_instantiated() -> None:
    incomplete: Any = _ComputeOnlyBackend
    with pytest.raises(TypeError, match="check_pbc"):
        incomplete()
