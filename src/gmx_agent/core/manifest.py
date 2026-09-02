"""`SKILL.md` manifest: the declarative half of a skill's dual contract.

Every skill ships two things that must agree: Python class attributes
(`name`/`requires`/`produces`, checked by the type system and unit tests)
and a `SKILL.md` file with YAML frontmatter (checked here, at discovery
time, so a human-readable listing can exist without importing every
skill's implementation). FR-SKILL-5 requires the two to be checked against
each other at startup, not lazily on first use -- a stale manifest must
break the whole CLI immediately, not just the one command that happens to
read it.

The manifest is located via `importlib.resources` relative to the skill's
own module/package, never a constructed filesystem path: skills ship as
installed package data, and a path built from `__file__` breaks under a
zipped or otherwise non-filesystem install (and would trip the project's
own absolute-path boundary guard besides).
"""

from __future__ import annotations

import re
import sys
from importlib import resources
from typing import Any

import yaml
from pydantic import BaseModel, Field, ValidationError

from gmx_agent.core.errors import InternalError
from gmx_agent.core.skill import Skill

MANIFEST_FILENAME = "SKILL.md"

# Frontmatter is `---\n<yaml>\n---\n<markdown body>`. DOTALL so `.` spans
# newlines; non-greedy `.*?` on the YAML block so the *first* closing `---`
# ends it, not the last one that happens to appear in the body.
_FRONTMATTER_PATTERN = re.compile(r"\A---[ \t]*\n(.*?)\n---[ \t]*\n?(.*)\Z", re.DOTALL)


class SkillManifest(BaseModel):
    """Parsed `SKILL.md` frontmatter plus its markdown body.

    `validation` is deliberately a free-form string, not a strict enum:
    the PRD's own validation-status enum is unresolved (OQ-6, deferred to
    ticket 30) and locking it down early here would have to be redone when
    that ticket lands. `FR-SKILL-6`'s "candidate" values --
    `verified-against-gmx` / `integration-tested` / `experimental` -- are a
    convention this ticket follows, not a constraint this model enforces.
    """

    name: str = Field(description="kebab-case skill name; must match the class attribute.")
    summary: str = Field(description="One-line description shown by `gmxa skills list`.")
    requires: list[str] = Field(
        default_factory=list, description="Upstream skill names this skill depends on."
    )
    produces: list[str] = Field(
        default_factory=list, description="Artifact *kinds* this skill writes, not metric names."
    )
    validation: str = Field(description="Validation status label, see FR-DOC-7 / OQ-6.")
    body: str = Field(default="", description="Markdown body after the frontmatter block.")


def parse_manifest_text(text: str, *, source: str) -> SkillManifest:
    """Parse a `SKILL.md` file's full text into a `SkillManifest`.

    `source` is only used for error messages (e.g. a package/path label);
    it never gates parsing behaviour.
    """
    match = _FRONTMATTER_PATTERN.match(text)
    if match is None:
        raise InternalError(
            f"{source}: SKILL.md must start with a YAML frontmatter block delimited by '---'"
        )
    frontmatter_text, body = match.group(1), match.group(2)
    try:
        raw: Any = yaml.safe_load(frontmatter_text)
    except yaml.YAMLError as exc:
        raise InternalError(f"{source}: SKILL.md frontmatter is not valid YAML: {exc}") from exc
    if not isinstance(raw, dict):
        raise InternalError(f"{source}: SKILL.md frontmatter must be a YAML mapping")
    try:
        return SkillManifest(**raw, body=body.strip())
    except ValidationError as exc:
        raise InternalError(f"{source}: SKILL.md frontmatter failed validation: {exc}") from exc


def load_manifest_for_skill(skill_cls: type[Skill[Any]]) -> SkillManifest:
    """Locate and parse `skill_cls`'s `SKILL.md`, which must live alongside
    the module `skill_cls` is defined in (i.e. in the same package).
    """
    module = sys.modules[skill_cls.__module__]
    package = module.__package__
    if not package:
        raise InternalError(
            f"skill '{skill_cls.name}': module '{skill_cls.__module__}' has no package, "
            "so its SKILL.md cannot be located"
        )
    try:
        manifest_text = (
            resources.files(package).joinpath(MANIFEST_FILENAME).read_text(encoding="utf-8")
        )
    except (FileNotFoundError, ModuleNotFoundError, NotADirectoryError) as exc:
        raise InternalError(
            f"skill '{skill_cls.name}': no {MANIFEST_FILENAME} found in package '{package}'"
        ) from exc
    return parse_manifest_text(manifest_text, source=f"{package}/{MANIFEST_FILENAME}")


def validate_manifest_matches_class(skill_cls: type[Skill[Any]], manifest: SkillManifest) -> None:
    """Raise `InternalError` naming every field where the manifest disagrees
    with the Python class attributes it must mirror (FR-SKILL-5).
    """
    mismatches: list[str] = []
    if manifest.name != skill_cls.name:
        mismatches.append(f"name (manifest={manifest.name!r}, class={skill_cls.name!r})")
    if tuple(manifest.requires) != tuple(skill_cls.requires):
        mismatches.append(
            f"requires (manifest={manifest.requires!r}, class={list(skill_cls.requires)!r})"
        )
    if tuple(manifest.produces) != tuple(skill_cls.produces):
        mismatches.append(
            f"produces (manifest={manifest.produces!r}, class={list(skill_cls.produces)!r})"
        )
    if mismatches:
        raise InternalError(
            f"skill '{skill_cls.name}': SKILL.md manifest disagrees with class attributes: "
            + "; ".join(mismatches)
        )


__all__ = [
    "MANIFEST_FILENAME",
    "SkillManifest",
    "load_manifest_for_skill",
    "parse_manifest_text",
    "validate_manifest_matches_class",
]
