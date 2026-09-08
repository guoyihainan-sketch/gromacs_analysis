"""Map MDAnalysis-style selection strings to GROMACS index group names."""

from __future__ import annotations

import re

_BOOLEAN_OPS = re.compile(r"\b(and|or|not)\b", re.IGNORECASE)


def approximate_selection_warning(selection: str) -> str | None:
    """Return a warning when a selection may not match MDAnalysis atom sets."""
    normalized = selection.strip()
    if not normalized:
        return None

    lower = normalized.lower()
    reasons: list[str] = []
    if _BOOLEAN_OPS.search(normalized):
        reasons.append("boolean operators cannot be translated to preset index groups")
    if "name ca" in lower:
        reasons.append("the GROMACS 'C-alpha' index group may include non-protein CA atoms")
    if not reasons:
        return None

    return (
        f"gmx backend uses approximate index-group mapping for selection "
        f"{selection!r}: {'; '.join(reasons)}. Results may differ from the "
        "MDAnalysis backend."
    )


def rmsd_group_names(selection: str) -> tuple[str, str]:
    """Return ``(fit_group, rmsd_group)`` for ``gmx rms`` interactive prompts."""
    normalized = selection.strip().lower()
    if "name ca" in normalized:
        return ("Backbone", "C-alpha")
    if normalized.startswith("backbone"):
        return ("Backbone", "Backbone")
    if "protein" in normalized:
        return ("Protein", "Protein")
    # Treat unknown selection strings as literal GROMACS group names.
    return (selection.strip(), selection.strip())


def rmsf_group_name(selection: str) -> str:
    normalized = selection.strip().lower()
    if "name ca" in normalized:
        return "C-alpha"
    if normalized.startswith("backbone"):
        return "Backbone"
    if "protein" in normalized:
        return "Protein"
    return selection.strip()
