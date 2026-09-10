"""Backend abstraction: a compute engine that declares what it can do.

Each capability gets its own method rather than one grab-bag `compute()`
call. RMSD and RMSF live here; the `gmx` subprocess backend
and richer per-analysis interfaces (PCA, ...) extend this ABC
without needing to change it further.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

from gmx_agent.core.capability import Capability


@dataclass(frozen=True)
class RmsdBackendResult:
    """RMSD per frame, already normalized to the framework's internal unit (nm).

    The units module (``gmx_agent.core.units``) is the single named seam for
    Å -> nm conversion; backends route exports through it.
    """

    rmsd_nm: list[float]
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class HbondPairRanking:
    """One donor-acceptor residue pair ranked by occurrence across the trajectory."""

    donor_resname: str
    donor_resid: int
    acceptor_resname: str
    acceptor_resid: int
    occurrence_count: int


@dataclass(frozen=True)
class HbondBackendResult:
    """Hydrogen-bond count per frame and the most frequent donor-acceptor pairs."""

    hbond_count: list[int]
    top_pairs: tuple[HbondPairRanking, ...]


@dataclass(frozen=True)
class RmsfBackendResult:
    """Per-residue RMS fluctuation, already normalized to nm and aggregated
    by residue id (duplicate resids within the selection -- e.g. a
    multi-atom-per-residue selection -- are pooled as the mass-weighted
    root-mean-square of the per-atom values, matching ``gmx rmsf -res``,
    so the two lists are always the same length and `resids` has no repeats).
    """

    resids: list[int]
    rmsf_nm: list[float]
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class GyrateBackendResult:
    """Per-frame radius of gyration and principal-axis components in nm.

    ``axis1_nm`` <= ``axis2_nm`` <= ``axis3_nm`` at every frame (sorted
    square roots of the gyration-tensor eigenvalues, after clipping
    numerical negatives to zero so a rank-deficient tensor stays finite).
    """

    gyrate_nm: list[float]
    axis1_nm: list[float]
    axis2_nm: list[float]
    axis3_nm: list[float]


class Backend(ABC):
    name: ClassVar[str]
    capabilities: ClassVar[frozenset[Capability]]

    @abstractmethod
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
    ) -> RmsdBackendResult: ...

    @abstractmethod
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
    ) -> RmsfBackendResult: ...

    @abstractmethod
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
    ) -> HbondBackendResult: ...

    @abstractmethod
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
    ) -> GyrateBackendResult: ...

    @abstractmethod
    def check_pbc(self, topology: Path, trajectory: Path, selection: str = "all") -> list[str]:
        """Return heuristic PBC warnings for a trajectory.

        A missing override cannot ship: an empty default would silently skip
        warnings (ARCHITECTURE.md).
        """
        ...
