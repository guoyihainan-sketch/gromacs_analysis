"""GROMACS ``.xvg`` parser (FR-BE-7).

Reads metadata lines (``@`` / ``#``) and numeric data columns. Malformed rows
with inconsistent column counts raise ``BackendError`` instead of silently
truncating.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from gmx_agent.core.errors import BackendError


@dataclass(frozen=True)
class XvgSeries:
    title: str = ""
    x_label: str = "Time"
    y_label: str = "Value"
    x_values: list[float] = field(default_factory=list)
    y_columns: list[list[float]] = field(default_factory=list)

    @property
    def primary_y(self) -> list[float]:
        if not self.y_columns:
            return []
        return self.y_columns[0]


def parse_xvg_text(text: str) -> XvgSeries:
    title = ""
    x_label = "Time"
    y_label = "Value"
    x_values: list[float] = []
    y_columns: list[list[float]] = []
    expected_columns: int | None = None

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#"):
            continue
        if line.startswith("@"):
            # Production `gmx` argv passes `-xvg none`, so these headers never
            # appear. Parsing them without a live GROMACS sample would fake units.
            continue
        if line.startswith("&"):
            continue

        parts = line.split()
        floats: list[float] = []
        for part in parts:
            try:
                # GROMACS `-xvg none` numeric tables follow LC_NUMERIC; a comma
                # locale writes 1,234 for 1.234. Dots stay valid floats, so
                # only commas are rewritten. We do not treat commas as thousands
                # separators.
                floats.append(float(part.replace(",", ".")))
            except ValueError as exc:
                raise BackendError(f"malformed .xvg data line: {raw_line!r}") from exc

        if len(floats) < 2:
            raise BackendError(f"malformed .xvg data line (need >=2 columns): {raw_line!r}")

        if expected_columns is None:
            expected_columns = len(floats)
            y_columns = [[] for _ in range(expected_columns - 1)]
        elif len(floats) != expected_columns:
            raise BackendError(
                f"inconsistent .xvg column count: expected {expected_columns}, "
                f"got {len(floats)} on line {raw_line!r}"
            )

        x_values.append(floats[0])
        for column_index, value in enumerate(floats[1:], start=0):
            y_columns[column_index].append(value)

    return XvgSeries(
        title=title,
        x_label=x_label,
        y_label=y_label,
        x_values=x_values,
        y_columns=y_columns,
    )


def parse_xvg_file(path: Path) -> XvgSeries:
    return parse_xvg_text(path.read_text(encoding="utf-8"))
