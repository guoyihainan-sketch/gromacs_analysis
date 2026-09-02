"""Backend abstraction: a compute engine that declares what it can do.

Each capability gets its own method rather than one grab-bag `compute()`
call. RMSD and RMSF (ticket 05) live here; the `gmx` subprocess backend
(ticket 10) and richer per-analysis interfaces (PCA, ...) extend this ABC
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


@dataclass(frozen=True)
class RmsfBackendResult:
    """Per-residue RMS fluctuation, already normalized to nm and aggregated
    by residue id (duplicate resids within the selection -- e.g. a
    multi-atom-per-residue selection -- are averaged together, so the two
    lists are always the same length and `resids` has no repeats).
    """

    resids: list[int]
    rmsf_nm: list[float]


@dataclass(frozen=True)
class GyrateBackendResult:
    """Per-frame radius of gyration and principal-axis components in nm.

    ``axis1_nm`` <= ``axis2_nm`` <= ``axis3_nm`` at every frame (sorted
    eigenvalue square roots of the gyration tensor).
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
        self, topology: Path, trajectory: Path, selection: str
    ) -> RmsdBackendResult: ...

    @abstractmethod
    def compute_rmsf(
        self, topology: Path, trajectory: Path, selection: str
    ) -> RmsfBackendResult: ...

    @abstractmethod
    def compute_gyrate(
        self, topology: Path, trajectory: Path, selection: str
    ) -> GyrateBackendResult: ...

    def check_pbc(self, topology: Path, trajectory: Path, selection: str = "all") -> list[str]:
        """Return heuristic PBC warnings for a trajectory; empty by default."""
        _ = (topology, trajectory, selection)
        return []
