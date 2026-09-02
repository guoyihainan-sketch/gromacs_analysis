"""The Skill contract: the seam every analysis capability is tested through.

A Skill declares its parameters as a pydantic model (`Params`) so the CLI can
derive options from field declarations instead of duplicating them by hand,
and returns a `SkillResult` that self-certifies the unit of every metric it
reports. Later tickets extend this contract (caching, run-directory metadata,
DAG dependencies); this ticket only builds what `rmsd` needs.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import StrEnum
from typing import ClassVar

from pydantic import BaseModel

from gmx_agent.backends.base import Backend
from gmx_agent.config.settings import Settings
from gmx_agent.core.capability import Capability


class SkillStatus(StrEnum):
    OK = "ok"
    FAILED = "failed"


@dataclass(frozen=True)
class SkillContext:
    """Everything a Skill needs to run that isn't its own parameters."""

    backend: Backend
    settings: Settings
    trace_id: str


@dataclass
class SkillResult:
    skill: str
    status: SkillStatus
    metrics: dict[str, float]
    units: dict[str, str]
    warnings: list[str] = field(default_factory=list)
    duration_s: float = 0.0
    backend_used: str = ""
    cache_hit: bool = False


class Skill(ABC):
    """Base class for every analysis capability."""

    name: ClassVar[str]
    description: ClassVar[str]
    requires: ClassVar[tuple[str, ...]] = ()
    produces: ClassVar[tuple[str, ...]]
    Params: ClassVar[type[BaseModel]]
    version: ClassVar[str] = "1"
    required_capabilities: ClassVar[frozenset[Capability]] = frozenset()

    @abstractmethod
    def run(self, ctx: SkillContext, params: BaseModel) -> SkillResult: ...
