"""Two discovery channels for skills, both funnelling through `register()`
so duplicate-name detection is uniform regardless of which channel a skill
arrived through (FR-SKILL-3/4):

(a) **In-package scan**: every immediate subpackage of `gmx_agent.skills`
    is treated as one skill (a `skill.py` module plus a `SKILL.md`
    manifest); importing `<subpackage>.skill` runs its `@register`
    decorator as a side effect. Adding a new skill here means adding a new
    subpackage -- this module never changes to pick it up.
(b) **Third-party entry points**: any installed distribution can register
    a `gmx_agent.skills` entry point pointing at a `Skill` subclass, so a
    pip package outside this repo can extend the registry without this
    repo importing it by name.

After both channels have run, every registered skill's `SKILL.md` is
checked against its class attributes (FR-SKILL-5). This runs once, at
`gmx_agent.skills` import time (see `skills/__init__.py`), so a broken
manifest fails the whole CLI at startup rather than only the one command
that happens to touch that skill.
"""

from __future__ import annotations

import importlib
import pkgutil
from importlib.metadata import entry_points

from gmx_agent.core.errors import InternalError
from gmx_agent.core.manifest import load_manifest_for_skill, validate_manifest_matches_class
from gmx_agent.core.skill import Skill
from gmx_agent.skills.registry import all_skills, register

BUILTIN_PACKAGE = "gmx_agent.skills"
ENTRY_POINT_GROUP = "gmx_agent.skills"


def discover_builtin_skills(package_name: str = BUILTIN_PACKAGE) -> None:
    """Import `<package_name>.<subpackage>.skill` for every immediate
    subpackage of `package_name`. Each such module is expected to decorate
    its `Skill` subclass with `@register` at module scope.
    """
    package = importlib.import_module(package_name)
    for module_info in pkgutil.iter_modules(package.__path__):
        if not module_info.ispkg:
            continue  # a bare module here would not have room for its own SKILL.md
        importlib.import_module(f"{package_name}.{module_info.name}.skill")


def discover_entrypoint_skills(group: str = ENTRY_POINT_GROUP) -> None:
    """Register every `Skill` subclass advertised under `group` in installed
    package metadata. An entry point may point directly at a class that is
    *not* already `@register`-decorated (the common third-party shape); it
    may also point at one that already self-registered on import (e.g. by
    also living in this repo) -- that case is a no-op, not a duplicate.
    """
    for entry_point in entry_points(group=group):
        loaded = entry_point.load()
        if not (isinstance(loaded, type) and issubclass(loaded, Skill)):
            raise InternalError(
                f"entry point '{entry_point.name}' in group '{group}' does not resolve to a "
                "Skill subclass"
            )
        already_registered = all_skills().get(loaded.name)
        if already_registered is loaded:
            continue
        register(loaded)


def validate_all_manifests() -> None:
    for skill_cls in all_skills().values():
        manifest = load_manifest_for_skill(skill_cls)
        validate_manifest_matches_class(skill_cls, manifest)


def discover_skills() -> None:
    """Run both discovery channels, then validate every manifest. Call once
    at process startup (`skills/__init__.py`'s import triggers this).
    """
    discover_builtin_skills()
    discover_entrypoint_skills()
    validate_all_manifests()


__all__ = [
    "BUILTIN_PACKAGE",
    "ENTRY_POINT_GROUP",
    "discover_builtin_skills",
    "discover_entrypoint_skills",
    "discover_skills",
    "validate_all_manifests",
]
