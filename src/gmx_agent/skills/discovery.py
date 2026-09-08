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
import logging
import pkgutil
from dataclasses import dataclass
from importlib.metadata import entry_points

from gmx_agent.core.errors import InternalError
from gmx_agent.core.manifest import load_manifest_for_skill, validate_manifest_matches_class
from gmx_agent.core.skill import Skill
from gmx_agent.skills.registry import all_skills, register

BUILTIN_PACKAGE = "gmx_agent.skills"
ENTRY_POINT_GROUP = "gmx_agent.skills"

_logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class FailedEntrypointSkill:
    """One third-party entry point that could not be turned into a usable
    skill, and why. Surfaced by `gmxa skills list` so a broken plugin is
    visible instead of silently absent.
    """

    name: str
    reason: str


_failed_entrypoints: list[FailedEntrypointSkill] = []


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


def _register_one_entrypoint_skill(entry_point: object, *, group: str) -> None:
    """Do the actual load-and-register work for one entry point, raising
    on any problem. Isolation (catch + record + continue) is the caller's
    job (`discover_entrypoint_skills`), so this stays a plain, fail-fast
    helper that is easy to reason about on its own.
    """
    loaded = entry_point.load()  # type: ignore[attr-defined]
    if not (isinstance(loaded, type) and issubclass(loaded, Skill)):
        raise InternalError(
            f"entry point '{entry_point.name}' in group '{group}' does not resolve to a "  # type: ignore[attr-defined]
            "Skill subclass"
        )
    already_registered = all_skills().get(loaded.name)
    if already_registered is loaded:
        return
    register(loaded)


def discover_entrypoint_skills(group: str = ENTRY_POINT_GROUP) -> None:
    """Register every `Skill` subclass advertised under `group` in installed
    package metadata. An entry point may point directly at a class that is
    *not* already `@register`-decorated (the common third-party shape); it
    may also point at one that already self-registered on import (e.g. by
    also living in this repo) -- that case is a no-op, not a duplicate.

    A third-party plugin is external input, not this project's own contract
    (contrast `discover_builtin_skills`/`validate_all_manifests`, which stay
    fail-fast): a bad import, a malformed class, or a colliding name in one
    plugin must only make that one plugin unavailable, recorded in
    `failed_entrypoint_skills()`, not break discovery for every other plugin
    or abort CLI startup (`skills/__init__.py` calls this at import time).
    """
    _failed_entrypoints.clear()
    for entry_point in entry_points(group=group):
        try:
            _register_one_entrypoint_skill(entry_point, group=group)
        except Exception as exc:  # noqa: BLE001 -- third-party input, isolate by design
            _logger.warning(
                "third-party skill entry point '%s' failed to load: %s", entry_point.name, exc
            )
            _failed_entrypoints.append(
                FailedEntrypointSkill(name=entry_point.name, reason=str(exc))
            )


def failed_entrypoint_skills() -> list[FailedEntrypointSkill]:
    """Third-party entry points that failed during the most recent
    `discover_entrypoint_skills()` call, for `gmxa skills list` to surface.
    """
    return list(_failed_entrypoints)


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
    "FailedEntrypointSkill",
    "discover_builtin_skills",
    "discover_entrypoint_skills",
    "discover_skills",
    "failed_entrypoint_skills",
    "validate_all_manifests",
]
