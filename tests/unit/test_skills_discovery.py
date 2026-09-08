"""Skill discovery seam: both channels (in-package scan, third-party entry
points) funnel through `register()` / `all_skills()`. The registry is a
process-wide singleton, so every test here restores it afterwards rather
than assuming a fresh one.
"""

from __future__ import annotations

import importlib
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

import gmx_agent.skills.registry as registry_module
from gmx_agent.core.skill import Skill
from gmx_agent.skills.discovery import (
    discover_builtin_skills,
    discover_entrypoint_skills,
    failed_entrypoint_skills,
)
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


class _FakeImportRaisingEntryPoint:
    """Stand-in for an `EntryPoint` whose `.load()` performs the real, lazy
    import of a third-party module -- so a module that raises at import
    time (the common third-party failure shape) raises here too, exactly
    like the real `importlib.metadata.EntryPoint.load()` would.
    """

    def __init__(self, name: str, module: str, attr: str) -> None:
        self.name = name
        self._module = module
        self._attr = attr

    def load(self) -> Any:
        module = importlib.import_module(self._module)
        return getattr(module, self._attr)


def _ensure_fixtures_on_path() -> None:
    if str(_FIXTURES_DIR) not in sys.path:
        sys.path.insert(0, str(_FIXTURES_DIR))


def _import_fake_third_party_skill() -> type[Skill[Any]]:
    _ensure_fixtures_on_path()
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


def test_entry_point_pointing_at_a_non_skill_class_is_isolated_not_fatal(
    monkeypatch: pytest.MonkeyPatch, _restore_registry: None
) -> None:
    """A malformed third-party entry point (bad shape, not an import
    failure) must not take down the whole discovery pass -- it becomes
    unavailable and shows up in failed_entrypoint_skills(), same as any
    other broken plugin."""
    monkeypatch.setattr(
        "gmx_agent.skills.discovery.entry_points",
        lambda group: [_FakeEntryPoint("not-a-skill", object)],
    )

    discover_entrypoint_skills()  # must not raise

    assert "not-a-skill" not in all_skills()
    failures = {failure.name: failure.reason for failure in failed_entrypoint_skills()}
    assert "Skill subclass" in failures["not-a-skill"]


def test_entry_point_with_duplicate_name_of_a_different_class_is_isolated_not_fatal(
    monkeypatch: pytest.MonkeyPatch, _restore_registry: None
) -> None:
    fake_skill_cls = _import_fake_third_party_skill()
    register(fake_skill_cls)
    monkeypatch.setattr(
        "gmx_agent.skills.discovery.entry_points",
        lambda group: [_FakeEntryPoint("fake-third-party", type("Other", (fake_skill_cls,), {}))],
    )

    discover_entrypoint_skills()  # must not raise

    assert all_skills()["fake-third-party"] is fake_skill_cls  # the original registration stands
    failures = {failure.name: failure.reason for failure in failed_entrypoint_skills()}
    assert "duplicate" in failures["fake-third-party"]


def test_entry_point_that_raises_on_import_is_isolated_and_others_still_load(
    monkeypatch: pytest.MonkeyPatch, _restore_registry: None
) -> None:
    """The common third-party failure shape: `entry_point.load()` triggers
    a module import that raises. That must only cost this one plugin, not
    the rest of discovery -- this is the exact scenario that used to make
    `gmxa --help` itself fail at process startup."""
    _ensure_fixtures_on_path()
    good_skill_cls = _import_fake_third_party_skill()
    monkeypatch.setattr(
        "gmx_agent.skills.discovery.entry_points",
        lambda group: [
            _FakeImportRaisingEntryPoint(
                "broken-third-party", "fake_third_party_skill_broken.skill", "Anything"
            ),
            _FakeEntryPoint("fake-third-party", good_skill_cls),
        ],
    )

    discover_entrypoint_skills()  # must not raise

    assert all_skills()["fake-third-party"] is good_skill_cls
    failures = {failure.name: failure.reason for failure in failed_entrypoint_skills()}
    assert "broken-third-party" in failures
    assert "simulated broken third-party skill" in failures["broken-third-party"]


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
