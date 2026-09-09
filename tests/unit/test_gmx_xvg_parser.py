"""GROMACS .xvg parser tests (ticket 10)."""

from pathlib import Path

import pytest

from gmx_agent.backends.xvg import parse_xvg_file, parse_xvg_text
from gmx_agent.core.errors import BackendError

_FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "gmx"


def test_parse_xvg_skips_at_metadata_because_gmx_uses_xvg_none() -> None:
    """Both production gmx call sites pass `-xvg none`, so `@` headers never
    arrive. Inventing a unit parse from fixture headers would not see real
    GROMACS output; keep `-xvg none` and ignore metadata lines.
    """
    series = parse_xvg_file(_FIXTURES / "normal.xvg")
    assert series.title == ""
    assert series.x_label == "Time"
    assert series.y_label == "Value"
    assert series.x_values == [0.0, 1.0, 2.0]
    assert series.y_columns == [[0.10, 0.15, 0.12], [0.20, 0.25, 0.22]]


def test_parse_empty_xvg_returns_no_data_rows() -> None:
    series = parse_xvg_file(_FIXTURES / "empty.xvg")
    assert series.x_values == []
    assert series.y_columns == []


def test_parse_xvg_with_legend_and_comments() -> None:
    series = parse_xvg_file(_FIXTURES / "with_legend.xvg")
    assert series.primary_y == [0.5, 0.6]


def test_malformed_column_count_raises_backend_error() -> None:
    with pytest.raises(BackendError, match="inconsistent .xvg column count"):
        parse_xvg_file(_FIXTURES / "malformed.xvg")


def test_non_numeric_data_line_raises_backend_error() -> None:
    with pytest.raises(BackendError, match="malformed .xvg data line"):
        parse_xvg_text("0.0 not-a-number\n")


def test_parse_xvg_locale_comma_decimals() -> None:
    series = parse_xvg_text("0,000 1,234\n")
    assert series.x_values == [0.0]
    assert series.primary_y == [1.234]
