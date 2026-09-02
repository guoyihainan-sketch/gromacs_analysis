"""Backend abstraction: a compute engine that declares what it can do.

Only the RMSD-relevant surface exists for this ticket. The `gmx` subprocess
backend (ticket 10) and richer per-analysis interfaces (RMSF, PCA; ticket 05)
extend this ABC without needing to change it, since each capability gets its
own method rather than one grab-bag `compute()` call.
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


class Backend(ABC):
    name: ClassVar[str]
    capabilities: ClassVar[frozenset[Capability]]

    @abstractmethod
    def compute_rmsd(
        self, topology: Path, trajectory: Path, selection: str
    ) -> RmsdBackendResult: ...

    def check_pbc(self, topology: Path, trajectory: Path, selection: str = "all") -> list[str]:
        """Return heuristic PBC warnings for a trajectory; empty by default."""
        _ = (topology, trajectory, selection)
        return []
