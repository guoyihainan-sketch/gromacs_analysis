"""In-process skill registry: a decorator plus name -> class lookups.

Directory scanning and third-party entry-point discovery (so a package
outside this repo can register a skill) live in `skills/discovery.py`, which
calls `register()` for each skill it finds -- this module stays a dict
behind a few functions, agnostic to how a class arrived.

`get()` was removed because nothing called it yet. `skills show <name>`
is the command that needs by-name lookup -- it comes back here as
`get_skill()`.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from gmx_agent.core.errors import InternalError, UserInputError
from gmx_agent.core.skill import SUPPORTS_FRAME_PARALLEL_UNDECLARED, Skill

_REGISTRY: dict[str, type[Skill[Any]]] = {}


def _raise_if_annotation_conflicts(skill_cls: type[Skill[Any]]) -> None:
    incoming = skill_cls.Params.model_fields
    for existing in _REGISTRY.values():
        for field_name, field_info in incoming.items():
            other = existing.Params.model_fields.get(field_name)
            if other is None or field_info.annotation == other.annotation:
                continue
            raise InternalError(
                f"conflicting Params field '{field_name}': "
                f"skill '{skill_cls.name}' annotates {field_info.annotation!r}, "
                f"skill '{existing.name}' annotates {other.annotation!r}"
            )


def register(skill_cls: type[Skill[Any]]) -> type[Skill[Any]]:
    """Class decorator: `@register` on a Skill subclass makes it discoverable by name.

    Also rejects a Params field that shares a name with an already-registered
    skill but has a different annotation. Default and description may differ:
    shared flags such as `selection` are allowed to.
    """
    declared = getattr(skill_cls, "supports_frame_parallel", SUPPORTS_FRAME_PARALLEL_UNDECLARED)
    if declared is SUPPORTS_FRAME_PARALLEL_UNDECLARED:
        raise InternalError(
            f"{skill_cls.__name__} must declare supports_frame_parallel = True or False"
        )
    if skill_cls.name in _REGISTRY:
        raise InternalError(f"duplicate skill registration for name '{skill_cls.name}'")
    _raise_if_annotation_conflicts(skill_cls)
    _REGISTRY[skill_cls.name] = skill_cls
    return skill_cls


def all_skills() -> Mapping[str, type[Skill[Any]]]:
    return dict(_REGISTRY)


def get_skill(name: str) -> type[Skill[Any]]:
    """Look up a registered skill by name, for commands (`run`, `skills show`)
    that address one skill directly rather than iterating all of them.
    """
    try:
        return _REGISTRY[name]
    except KeyError:
        known = ", ".join(sorted(_REGISTRY)) or "(none registered)"
        raise UserInputError(f"unknown skill '{name}'; known skills: {known}") from None
