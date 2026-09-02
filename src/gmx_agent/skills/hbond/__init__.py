"""The `hbond` skill package: `skill.py` (the Python contract) plus
`SKILL.md` (its declarative manifest, checked against the class attributes
below at discovery time -- see `core/manifest.py`).
"""

from gmx_agent.skills.hbond.skill import HbondParams, HbondSkill

__all__ = ["HbondParams", "HbondSkill"]
