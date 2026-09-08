"""Pins the functions moved out of `cli/run.py` (phase 2.1 / 2.2)."""

from __future__ import annotations

import pytest

from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend
from gmx_agent.core.capability import (
    Capability,
    _collect_required_capabilities,
    validate_skill_capabilities,
)
from gmx_agent.core.dag import build_execution_plan
from gmx_agent.core.errors import BackendError
from gmx_agent.core.params import build_params_for_skills
from gmx_agent.skills.registry import get_skill


def test_build_params_for_skills_filters_to_each_model() -> None:
    params = build_params_for_skills(
        ["rmsd", "fel"], {"demo": True, "bins": 12, "selection": "name CA"}
    )
    assert params["rmsd"].demo is True
    assert params["rmsd"].selection == "name CA"
    assert not hasattr(params["rmsd"], "bins")
    assert params["fel"].bins == 12


def test_validate_skill_capabilities_rejects_missing_capability() -> None:
    class _Empty:
        name = "empty"
        capabilities = frozenset()

    with pytest.raises(BackendError, match="does not support required capability"):
        validate_skill_capabilities(get_skill("rmsd"), _Empty())  # type: ignore[arg-type]


def test_collect_required_capabilities_unions_plan_steps() -> None:
    plan = build_execution_plan(["rmsd", "rmsf"], get_skill=get_skill)
    required = _collect_required_capabilities(plan)
    assert Capability.RMSD in required
    assert Capability.RMSF in required
    validate_skill_capabilities(get_skill("rmsd"), MDAnalysisBackend())
