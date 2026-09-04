"""Map MDAnalysis-style selection strings to GROMACS index group names."""

from __future__ import annotations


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
