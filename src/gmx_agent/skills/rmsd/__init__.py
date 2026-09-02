"""The `rmsd` skill package: `skill.py` (the Python contract) plus `SKILL.md`
(its declarative manifest, checked against the class attributes below at
discovery time -- see `core/manifest.py`).

Re-exports `RmsdParams`/`RmsdSkill` so `from gmx_agent.skills.rmsd import
RmsdSkill` keeps working after the module-to-package move (ticket 05); only
the file location changed, not the import path.
"""

from gmx_agent.skills.rmsd.skill import RmsdParams, RmsdSkill

__all__ = ["RmsdParams", "RmsdSkill"]
