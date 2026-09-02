"""Skill discovery seam: both channels (in-package scan, third-party entry
points) funnel through `register()` / `all_skills()`. The registry is a
process-wide singleton, so every test here restores it afterwards rather
than assuming a fresh one.
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

import gmx_agent.skills.registry as registry_module
from gmx_agent.core.errors import InternalError
from gmx_agent.core.skill import Skill
from gmx_agent.skills.discovery import discover_builtin_skills, discover_entrypoint_skills
from gmx_agent.skills.registry import all_skills, register

_FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures"


@pytest.fixture
def _restore_registry() -> Iterator[None]:
    before = dict(registry_module._REGISTRY)
    try:
        yield
    finally:
        registry_module._REGISTRY.clear()
        registry_module._REGISTRY.update(before)


class _FakeEntryPoint:
    """Stand-in for `importlib.metadata.EntryPoint`: only `.name`/`.load()`
    are used by discovery, so nothing else needs implementing.
    """

    def __init__(self, name: str, target: Any) -> None:
        self.name = name
        self._target = target

    def load(self) -> Any:
        return self._target


def _import_fake_third_party_skill() -> type[Skill[Any]]:
    if str(_FIXTURES_DIR) not in sys.path:
        sys.path.insert(0, str(_FIXTURES_DIR))
    from fake_third_party_skill.skill import FakeThirdPartySkill

    return FakeThirdPartySkill


def test_in_package_scan_registers_the_built_in_rmsd_skill(_restore_registry: None) -> None:
    discover_builtin_skills()

    assert "rmsd" in all_skills()


def test_entry_point_skill_appears_in_the_registry_without_being_installed(
    monkeypatch: pytest.MonkeyPatch, _restore_registry: None
) -> None:
    fake_skill_cls = _import_fake_third_party_skill()
    monkeypatch.setattr(
        "gmx_agent.skills.discovery.entry_points",
        lambda group: [_FakeEntryPoint("fake-third-party", fake_skill_cls)],
    )

    discover_entrypoint_skills()

    assert all_skills()["fake-third-party"] is fake_skill_cls


def test_entry_point_pointing_at_a_non_skill_class_raises_internal_error(
    monkeypatch: pytest.MonkeyPatch, _restore_registry: None
) -> None:
    monkeypatch.setattr(
        "gmx_agent.skills.discovery.entry_points",
        lambda group: [_FakeEntryPoint("not-a-skill", object)],
    )

    with pytest.raises(InternalError, match="Skill subclass"):
        discover_entrypoint_skills()


def test_entry_point_with_duplicate_name_of_a_different_class_raises_internal_error(
    monkeypatch: pytest.MonkeyPatch, _restore_registry: None
) -> None:
    fake_skill_cls = _import_fake_third_party_skill()
    register(fake_skill_cls)
    monkeypatch.setattr(
        "gmx_agent.skills.discovery.entry_points",
        lambda group: [_FakeEntryPoint("fake-third-party", type("Other", (fake_skill_cls,), {}))],
    )

    with pytest.raises(InternalError, match="duplicate"):
        discover_entrypoint_skills()


def test_entry_point_already_self_registered_via_decorator_is_not_a_duplicate(
    monkeypatch: pytest.MonkeyPatch, _restore_registry: None
) -> None:
    fake_skill_cls = _import_fake_third_party_skill()
    register(fake_skill_cls)
    monkeypatch.setattr(
        "gmx_agent.skills.discovery.entry_points",
        lambda group: [_FakeEntryPoint("fake-third-party", fake_skill_cls)],
    )

    discover_entrypoint_skills()  # must not raise

    assert all_skills()["fake-third-party"] is fake_skill_cls
