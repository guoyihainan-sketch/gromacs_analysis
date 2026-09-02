"""The `rmsf` skill package: `skill.py` (the Python contract) plus
`SKILL.md` (its declarative manifest, checked against the class attributes
below at discovery time -- see `core/manifest.py`).
"""

from gmx_agent.skills.rmsf.skill import RmsfParams, RmsfSkill

__all__ = ["RmsfParams", "RmsfSkill"]
