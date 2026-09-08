"""Capabilities a backend can offer and a skill can require.

Backends declare the set they support; skills declare the set they need.
The CLI validates the former is a superset of the latter before running a
skill, so an unsupported combination fails fast with an actionable error
instead of a deep stack trace from inside the backend.
"""

from __future__ import annotations

from enum import StrEnum
from typing import TYPE_CHECKING, Any

from gmx_agent.core.errors import BackendError

if TYPE_CHECKING:
    from gmx_agent.backends.base import Backend
    from gmx_agent.core.dag import ExecutionPlan
    from gmx_agent.core.skill import Skill


class Capability(StrEnum):
    RMSD = "rmsd"
    RMSF = "rmsf"
    HBOND = "hbond"
    GYRATE = "gyrate"


def validate_skill_capabilities(skill_cls: type[Skill[Any]], backend: Backend) -> None:
    missing = skill_cls.required_capabilities - backend.capabilities
    if missing:
        names = ", ".join(sorted(capability.value for capability in missing))
        raise BackendError(
            f"backend '{backend.name}' does not support required capability: {names}"
        )


def _collect_required_capabilities(plan: ExecutionPlan) -> frozenset[Capability]:
    from gmx_agent.skills.registry import get_skill

    required: set[Capability] = set()
    for step in plan.steps:
        required.update(get_skill(step.skill).required_capabilities)
    return frozenset(required)
