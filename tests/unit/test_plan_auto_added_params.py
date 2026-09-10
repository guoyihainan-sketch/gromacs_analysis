"""Auto-added DAG skills inherit Params only when dependers agree."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

import gmx_agent.skills  # noqa: F401 -- register built-in skills
import gmx_agent.skills.registry as registry_module
from gmx_agent.core.dag import build_execution_plan
from gmx_agent.core.errors import UserInputError
from gmx_agent.core.plan import UserPlan, UserPlanStep, params_for_execution_plan
from gmx_agent.skills.fel.skill import FelSkill
from gmx_agent.skills.registry import get_skill, register


class _SecondPcaDepender(FelSkill):
    name = "fel_alt"


@pytest.fixture
def second_pca_depender() -> Iterator[None]:
    before = dict(registry_module._REGISTRY)
    register(_SecondPcaDepender)
    try:
        yield
    finally:
        registry_module._REGISTRY.clear()
        registry_module._REGISTRY.update(before)


def _plan_with_two_pca_dependers(
    *,
    fel_params: dict[str, object],
    alt_params: dict[str, object],
) -> UserPlan:
    return UserPlan(
        trajectory=Path("traj.xtc"),
        topology=Path("topo.gro"),
        thought="two consumers of auto-added pca",
        steps=[
            UserPlanStep(skill="fel", params=fel_params, rationale="landscape"),
            UserPlanStep(skill="fel_alt", params=alt_params, rationale="alt landscape"),
        ],
    )


def test_auto_added_pca_rejects_conflicting_selection(
    second_pca_depender: None,
) -> None:
    user_plan = _plan_with_two_pca_dependers(
        fel_params={"selection": "backbone"},
        alt_params={"selection": "name CA"},
    )
    execution = build_execution_plan(["fel", "fel_alt"], get_skill=get_skill)

    with pytest.raises(
        UserInputError,
        match=(
            "auto-added skill 'pca' is required by fel, fel_alt, "
            "which disagree on selection; resolve the contradiction in the plan"
        ),
    ):
        params_for_execution_plan(user_plan, execution)


def test_auto_added_pca_inherits_agreed_selection(second_pca_depender: None) -> None:
    user_plan = _plan_with_two_pca_dependers(
        fel_params={"selection": "backbone"},
        alt_params={"selection": "backbone"},
    )
    execution = build_execution_plan(["fel", "fel_alt"], get_skill=get_skill)

    params = params_for_execution_plan(user_plan, execution)

    assert params["pca"].selection == "backbone"


def test_auto_added_pca_rejects_conflicting_demo(second_pca_depender: None) -> None:
    user_plan = _plan_with_two_pca_dependers(
        fel_params={"demo": True},
        alt_params={"demo": False},
    )
    execution = build_execution_plan(["fel", "fel_alt"], get_skill=get_skill)

    with pytest.raises(
        UserInputError,
        match=(
            "auto-added skill 'pca' is required by fel, fel_alt, "
            "which disagree on demo; resolve the contradiction in the plan"
        ),
    ):
        params_for_execution_plan(user_plan, execution)


def test_auto_added_pca_ignores_disagreement_on_non_inherited_fields(
    second_pca_depender: None,
) -> None:
    user_plan = _plan_with_two_pca_dependers(
        fel_params={"bins": 12},
        alt_params={"bins": 40},
    )
    execution = build_execution_plan(["fel", "fel_alt"], get_skill=get_skill)

    params = params_for_execution_plan(user_plan, execution)

    assert "bins" not in type(params["pca"]).model_fields
    assert params["fel"].bins == 12
    assert params["fel_alt"].bins == 40
