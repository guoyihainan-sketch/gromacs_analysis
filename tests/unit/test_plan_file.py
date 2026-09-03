"""User plan file models and validation (ticket 22)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from gmx_agent.core.errors import UserInputError
from gmx_agent.core.plan import UserPlan, UserPlanStep, load_user_plan, validate_user_plan
from gmx_agent.skills.registry import all_skills


def test_load_user_plan_parses_yaml_into_user_plan(tmp_path: Path) -> None:
    plan_path = tmp_path / "plan.yaml"
    plan_path.write_text(
        yaml.safe_dump(
            {
                "trajectory": "traj.dcd",
                "topology": "topo.psf",
                "thought": "Compare RMSD and RMSF on the same trajectory.",
                "steps": [
                    {
                        "skill": "rmsd",
                        "params": {"demo": True},
                        "rationale": "Baseline backbone deviation.",
                    },
                ],
            }
        )
    )

    plan = load_user_plan(plan_path)

    assert isinstance(plan, UserPlan)
    assert plan.thought == "Compare RMSD and RMSF on the same trajectory."
    assert len(plan.steps) == 1
    assert plan.steps[0].skill == "rmsd"
    assert plan.steps[0].params == {"demo": True}
    assert plan.steps[0].rationale == "Baseline backbone deviation."


def test_validate_user_plan_unknown_skill_lists_all_known_skills() -> None:
    plan = UserPlan(
        trajectory=Path("t.dcd"),
        topology=Path("t.psf"),
        thought="x",
        steps=[
            UserPlanStep(
                skill="not-a-real-skill",
                params={},
                rationale="y",
            )
        ],
    )

    with pytest.raises(UserInputError, match="unknown skill 'not-a-real-skill'"):
        validate_user_plan(plan)

    known = ", ".join(sorted(all_skills()))
    with pytest.raises(UserInputError, match=known):
        validate_user_plan(plan)


def test_validate_user_plan_invalid_params_names_skill_and_field() -> None:
    plan = UserPlan(
        trajectory=Path("t.dcd"),
        topology=Path("t.psf"),
        thought="x",
        steps=[
            UserPlanStep(
                skill="rmsd",
                params={"selection": 123},
                rationale="bad type",
            )
        ],
    )

    with pytest.raises(UserInputError, match="rmsd") as exc_info:
        validate_user_plan(plan)
    message = str(exc_info.value)
    assert "selection" in message
    assert "ValidationError" not in message


def test_validate_user_plan_accepts_demo_params() -> None:
    plan = UserPlan(
        trajectory=Path("t.dcd"),
        topology=Path("t.psf"),
        thought="demo run",
        steps=[
            UserPlanStep(
                skill="rmsd",
                params={"demo": True},
                rationale="smoke",
            )
        ],
    )

    validate_user_plan(plan)
