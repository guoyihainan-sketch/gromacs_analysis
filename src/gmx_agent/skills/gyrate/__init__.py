"""The `gyrate` skill package: `skill.py` (the Python contract) plus
`SKILL.md` (its declarative manifest, checked against the class attributes
below at discovery time -- see `core/manifest.py`).
"""

from gmx_agent.skills.gyrate.skill import GyrateParams, GyrateSkill

__all__ = ["GyrateParams", "GyrateSkill"]
