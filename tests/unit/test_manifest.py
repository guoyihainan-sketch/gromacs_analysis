"""SKILL.md manifest seam: parsing frontmatter text and checking it against
a skill's class attributes. Public interface only -- no reach into regex
internals.
"""

from __future__ import annotations

from typing import ClassVar

import pytest
from pydantic import BaseModel

from gmx_agent.core.capability import Capability
from gmx_agent.core.errors import InternalError
from gmx_agent.core.manifest import (
    SkillManifest,
    load_manifest_for_skill,
    parse_manifest_text,
    validate_manifest_matches_class,
)
from gmx_agent.core.skill import Skill, SkillContext, SkillResult
from gmx_agent.skills.rmsd.skill import RmsdSkill

VALID_MANIFEST_TEXT = """---
name: toy
summary: A toy skill for manifest tests
requires: [rmsd]
produces: [timeseries]
validation: experimental
---

# toy

Body text describing the toy skill.
"""


class _ToyParams(BaseModel):
    pass


class _ToySkill(Skill[_ToyParams]):
    name = "toy"
    description = "A toy skill for manifest tests."
    requires: ClassVar[tuple[str, ...]] = ("rmsd",)
    produces: ClassVar[tuple[str, ...]] = ("timeseries",)
    Params = _ToyParams
    required_capabilities: ClassVar[frozenset[Capability]] = frozenset()

    def run(self, ctx: SkillContext, params: _ToyParams) -> SkillResult:
        raise NotImplementedError


def test_parse_manifest_text_reads_frontmatter_fields_and_body() -> None:
    manifest = parse_manifest_text(VALID_MANIFEST_TEXT, source="test")

    assert manifest.name == "toy"
    assert manifest.summary == "A toy skill for manifest tests"
    assert manifest.requires == ["rmsd"]
    assert manifest.produces == ["timeseries"]
    assert manifest.validation == "experimental"
    assert "Body text describing the toy skill." in manifest.body


def test_parse_manifest_text_without_frontmatter_delimiters_raises_internal_error() -> None:
    with pytest.raises(InternalError, match="frontmatter"):
        parse_manifest_text("# no frontmatter here\n", source="test")


def test_parse_manifest_text_with_malformed_yaml_raises_internal_error() -> None:
    text = "---\nname: [unterminated\n---\nbody\n"

    with pytest.raises(InternalError, match="not valid YAML"):
        parse_manifest_text(text, source="test")


def test_parse_manifest_text_missing_required_field_raises_internal_error() -> None:
    text = "---\nname: toy\n---\nbody\n"

    with pytest.raises(InternalError, match="failed validation"):
        parse_manifest_text(text, source="test")


def test_validate_manifest_matches_class_passes_when_consistent() -> None:
    manifest = SkillManifest(
        name="toy", summary="s", requires=["rmsd"], produces=["timeseries"], validation="x"
    )

    validate_manifest_matches_class(_ToySkill, manifest)  # must not raise


def test_validate_manifest_matches_class_names_the_differing_field_on_name_mismatch() -> None:
    manifest = SkillManifest(
        name="not-toy", summary="s", requires=["rmsd"], produces=["timeseries"], validation="x"
    )

    with pytest.raises(InternalError, match="name"):
        validate_manifest_matches_class(_ToySkill, manifest)


def test_validate_manifest_matches_class_names_the_differing_field_on_requires_mismatch() -> None:
    manifest = SkillManifest(
        name="toy",
        summary="s",
        requires=["something-else"],
        produces=["timeseries"],
        validation="x",
    )

    with pytest.raises(InternalError, match="requires"):
        validate_manifest_matches_class(_ToySkill, manifest)


def test_validate_manifest_matches_class_names_the_differing_field_on_produces_mismatch() -> None:
    manifest = SkillManifest(
        name="toy", summary="s", requires=["rmsd"], produces=["per_residue"], validation="x"
    )

    with pytest.raises(InternalError, match="produces"):
        validate_manifest_matches_class(_ToySkill, manifest)


def test_load_manifest_for_skill_finds_the_real_rmsd_manifest() -> None:
    manifest = load_manifest_for_skill(RmsdSkill)

    assert manifest.name == "rmsd"
    assert manifest.produces == ["timeseries", "table", "plot"]


def test_load_manifest_for_skill_module_without_package_raises_internal_error() -> None:
    import sys
    import types

    fake_module = types.ModuleType("_fake_manifest_test_module_no_package")
    fake_module.__package__ = None
    sys.modules[fake_module.__name__] = fake_module
    try:

        class _NoPackageSkill(Skill[_ToyParams]):
            name = "no-package"
            description = "d"
            Params = _ToyParams

            def run(self, ctx: SkillContext, params: _ToyParams) -> SkillResult:
                raise NotImplementedError

        _NoPackageSkill.__module__ = fake_module.__name__

        with pytest.raises(InternalError, match="has no package"):
            load_manifest_for_skill(_NoPackageSkill)
    finally:
        del sys.modules[fake_module.__name__]


def test_load_manifest_for_skill_missing_manifest_file_raises_internal_error() -> None:
    import sys
    import types

    fake_module = types.ModuleType("_fake_manifest_test_module_missing_file")
    fake_module.__package__ = "gmx_agent.skills._nonexistent_fake_package_for_test"
    sys.modules[fake_module.__name__] = fake_module
    try:

        class _NoManifestSkill(Skill[_ToyParams]):
            name = "no-manifest"
            description = "d"
            Params = _ToyParams

            def run(self, ctx: SkillContext, params: _ToyParams) -> SkillResult:
                raise NotImplementedError

        _NoManifestSkill.__module__ = fake_module.__name__

        with pytest.raises(InternalError, match="no SKILL.md"):
            load_manifest_for_skill(_NoManifestSkill)
    finally:
        del sys.modules[fake_module.__name__]
