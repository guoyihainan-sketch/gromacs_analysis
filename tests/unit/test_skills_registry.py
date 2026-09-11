"""Registry seam: `register`/`all_skills`/`get_skill`, independent of how a
skill was discovered.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from pydantic import BaseModel, Field

import gmx_agent.skills.registry as registry_module
from gmx_agent.core.errors import InternalError, UserInputError
from gmx_agent.core.skill import Skill, SkillContext, SkillResult
from gmx_agent.skills.registry import all_skills, get_skill, register


class _Params(BaseModel):
    pass


def _make_toy_skill(name: str, *, params_model: type[BaseModel] = _Params) -> type[Skill[Any]]:
    class _Toy(Skill[Any]):
        pass

    _Toy.name = name
    _Toy.description = "toy"
    _Toy.requires = ()
    _Toy.produces = ()
    _Toy.Params = params_model
    _Toy.required_capabilities = frozenset()
    _Toy.supports_frame_parallel = True

    def run(self: Any, ctx: SkillContext, params: Any) -> SkillResult:
        raise NotImplementedError

    _Toy.run = run  # type: ignore[method-assign]
    return _Toy


@pytest.fixture
def _restore_registry() -> Iterator[None]:
    before = dict(registry_module._REGISTRY)
    try:
        yield
    finally:
        registry_module._REGISTRY.clear()
        registry_module._REGISTRY.update(before)


def test_register_rejects_skill_that_does_not_declare_supports_frame_parallel(
    _restore_registry: None,
) -> None:
    toy = _make_toy_skill("undeclared-frame-parallel")
    delattr(toy, "supports_frame_parallel")

    with pytest.raises(InternalError, match="supports_frame_parallel"):
        register(toy)


def test_register_makes_a_skill_visible_via_all_skills(_restore_registry: None) -> None:
    toy = _make_toy_skill("toy-registry-test")

    register(toy)

    assert all_skills()["toy-registry-test"] is toy


def test_register_duplicate_name_raises_internal_error(_restore_registry: None) -> None:
    register(_make_toy_skill("dup-registry-test"))

    with pytest.raises(InternalError, match="duplicate"):
        register(_make_toy_skill("dup-registry-test"))


def test_register_rejects_same_params_field_name_with_different_annotation(
    _restore_registry: None,
) -> None:
    class _StrCutoffParams(BaseModel):
        cutoff: str = Field(default="wide", description="Cutoff as a string.")

    class _IntCutoffParams(BaseModel):
        cutoff: int = Field(default=1, description="Cutoff as an integer.")

    register(_make_toy_skill("cutoff-str-skill", params_model=_StrCutoffParams))

    with pytest.raises(InternalError, match="cutoff"):
        register(_make_toy_skill("cutoff-int-skill", params_model=_IntCutoffParams))


def test_register_allows_same_params_field_name_when_only_default_or_description_differs(
    _restore_registry: None,
) -> None:
    class _CaSelectionParams(BaseModel):
        selection: str = Field(
            default="protein and name CA",
            description="MDAnalysis atom selection. Default: protein and name CA.",
        )

    class _AllSelectionParams(BaseModel):
        selection: str = Field(
            default="all",
            description="Atoms to count H-bonds on. Default all, not CA.",
        )

    ca = _make_toy_skill("selection-ca-skill", params_model=_CaSelectionParams)
    whole = _make_toy_skill("selection-all-skill", params_model=_AllSelectionParams)

    register(ca)
    register(whole)

    skills = all_skills()
    assert skills["selection-ca-skill"] is ca
    assert skills["selection-all-skill"] is whole


def test_get_skill_returns_the_registered_class(_restore_registry: None) -> None:
    toy = _make_toy_skill("get-skill-test")
    register(toy)

    assert get_skill("get-skill-test") is toy


def test_get_skill_unknown_name_lists_known_skills() -> None:
    with pytest.raises(UserInputError, match="rmsd"):
        get_skill("does-not-exist")
