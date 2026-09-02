"""Unit conversion seam: round-trip consistency between angstrom and nanometre."""

import pytest

from gmx_agent.core.units import (
    ANGSTROM_PER_NM,
    angstrom_to_nm,
    angstrom_to_nm_series,
    nm_to_angstrom,
)


@pytest.mark.parametrize("angstrom", [0.0, 1.0, 3.5, 10.0, 4.3788399])
def test_angstrom_nm_round_trip(angstrom: float) -> None:
    assert nm_to_angstrom(angstrom_to_nm(angstrom)) == pytest.approx(angstrom)
    assert angstrom_to_nm(nm_to_angstrom(angstrom)) == pytest.approx(angstrom)


def test_angstrom_per_nm_is_ten() -> None:
    assert ANGSTROM_PER_NM == 10.0


def test_angstrom_to_nm_series_converts_every_element() -> None:
    source = [0.0, 10.0, 43.788399]
    assert angstrom_to_nm_series(source) == pytest.approx([0.0, 1.0, 4.3788399])
