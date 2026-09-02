"""Single source of truth for the installed distribution's name and version.

Both `cli/main.py` (`--version`) and `cli/run.py` (manifest's `tool_version`)
need `importlib_metadata.version(...)` for the same distribution name.
`run.py` cannot import it from `main.py`: `main.py` already imports
`register_skill_commands` from `run.py`, so the reverse import would be
circular. Living in `core/` breaks that cycle without either module owning
the other's concern.
"""

from __future__ import annotations

from importlib import metadata as importlib_metadata

PACKAGE_NAME = "gmx-agent"


def tool_version() -> str:
    return importlib_metadata.version(PACKAGE_NAME)


__all__ = ["PACKAGE_NAME", "tool_version"]
