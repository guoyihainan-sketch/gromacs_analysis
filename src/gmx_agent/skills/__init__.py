"""Skill package: importing this discovers and validates every skill, both
built-in (in-package scan) and third-party (entry points) -- see
`discovery.py`. This runs once, at first import of this package.
"""

from gmx_agent.skills.discovery import discover_skills

discover_skills()
