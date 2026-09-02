"""Capabilities a backend can offer and a skill can require.

Backends declare the set they support; skills declare the set they need.
The CLI validates the former is a superset of the latter before running a
skill, so an unsupported combination fails fast with an actionable error
instead of a deep stack trace from inside the backend.
"""

from __future__ import annotations

from enum import StrEnum


class Capability(StrEnum):
    RMSD = "rmsd"
    RMSF = "rmsf"
    HBOND = "hbond"
    GYRATE = "gyrate"
