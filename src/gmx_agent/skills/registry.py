"""In-process skill registry: a decorator plus a name -> class lookup.

Directory scanning and third-party entry-point discovery (so a package
outside this repo can register a skill) are ticket 05's. This is deliberately
just a dict behind two functions.

A by-name `get()` lookup used to live here too, but nothing called it --
command registration iterates `all_skills()` instead -- so it was removed in
the review-round cleanup. A later ticket reintroduces by-name lookup together
with the commands that actually need it.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from gmx_agent.core.errors import InternalError
from gmx_agent.core.skill import Skill

_REGISTRY: dict[str, type[Skill[Any]]] = {}


def register(skill_cls: type[Skill[Any]]) -> type[Skill[Any]]:
    """Class decorator: `@register` on a Skill subclass makes it discoverable by name."""
    if skill_cls.name in _REGISTRY:
        raise InternalError(f"duplicate skill registration for name '{skill_cls.name}'")
    _REGISTRY[skill_cls.name] = skill_cls
    return skill_cls


def all_skills() -> Mapping[str, type[Skill[Any]]]:
    return dict(_REGISTRY)
