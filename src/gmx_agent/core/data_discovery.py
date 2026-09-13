"""Discovered MD inputs (topology / trajectory / optional index)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class DiscoveredInputs:
    topology: Path
    trajectory: Path
    index: Path | None = None


__all__ = ["DiscoveredInputs"]
