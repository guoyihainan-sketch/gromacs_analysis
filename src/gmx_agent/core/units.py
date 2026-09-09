"""Framework unit conversions.

Internal lengths are nanometres (nm). Plots and CSV tables use ``frame_index``,
not a picosecond axis. Backends whose native length unit is the angstrom must
route exports through ``angstrom_to_nm`` so callers never perform ad-hoc division.
"""

from __future__ import annotations

ANGSTROM_PER_NM = 10.0


def angstrom_to_nm(value: float) -> float:
    return value / ANGSTROM_PER_NM


def nm_to_angstrom(value: float) -> float:
    return value * ANGSTROM_PER_NM


def angstrom_to_nm_series(values: list[float]) -> list[float]:
    return [angstrom_to_nm(value) for value in values]
