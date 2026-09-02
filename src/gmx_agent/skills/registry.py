"""In-process skill registry: a decorator plus a name -> class lookup.

Directory scanning and third-party entry-point discovery (so a package
outside this repo can register a skill) are ticket 05's. This is deliberately
just a dict behind two functions.
"""

from __future__ import annotations

from collections.abc import Mapping

from gmx_agent.core.errors import InternalError
from gmx_agent.core.skill import Skill

_REGISTRY: dict[str, type[Skill]] = {}


def register(skill_cls: type[Skill]) -> type[Skill]:
    """Class decorator: `@register` on a Skill subclass makes it discoverable by name."""
    if skill_cls.name in _REGISTRY:
        raise InternalError(f"duplicate skill registration for name '{skill_cls.name}'")
    _REGISTRY[skill_cls.name] = skill_cls
    return skill_cls


def get(name: str) -> type[Skill]:
    try:
        return _REGISTRY[name]
    except KeyError:
        known = ", ".join(sorted(_REGISTRY)) or "(none registered)"
        raise InternalError(f"no skill registered under name '{name}'; known: {known}") from None


def all_skills() -> Mapping[str, type[Skill]]:
    return dict(_REGISTRY)
