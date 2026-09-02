"""The Skill contract: the seam every analysis capability is tested through.

A Skill declares its parameters as a pydantic model (`Params`) so the CLI can
derive options from field declarations instead of duplicating them by hand,
and returns a `SkillResult` that self-certifies the unit of every metric it
reports. Later tickets extend this contract (caching, run-directory metadata,
DAG dependencies); this ticket only builds what `rmsd` needs.

`Skill` is generic in its params type (`Skill[RmsdParams]`, etc.) so a
subclass's `run()` can declare its concrete `Params` type instead of the
wider `BaseModel` the ABC uses -- narrowing is expressed to the type checker
via the type parameter, not by an `assert isinstance(...)` that `python -O`
would strip.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import StrEnum
from typing import ClassVar, Generic, TypeVar

from pydantic import BaseModel

from gmx_agent.backends.base import Backend
from gmx_agent.config.settings import Settings
from gmx_agent.core.capability import Capability


class SkillStatus(StrEnum):
    OK = "ok"
    FAILED = "failed"


class MetricKind(StrEnum):
    """How a metric's value should render, without the printer knowing its name."""

    FLOAT = "float"
    COUNT = "count"
    BOOLEAN = "boolean"


@dataclass(frozen=True)
class Metric:
    """A single reported value: enough type information to render itself.

    `unit` is empty for `COUNT` and `BOOLEAN` kinds, whose rendering does not
    need one.
    """

    value: float
    unit: str = ""
    kind: MetricKind = MetricKind.FLOAT

    def render(self) -> str:
        if self.kind is MetricKind.BOOLEAN:
            return "yes" if self.value else "no"
        if self.kind is MetricKind.COUNT:
            return str(int(self.value))
        return f"{self.value:.6f} {self.unit}"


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
    metrics: dict[str, Metric]
    warnings: list[str] = field(default_factory=list)
    duration_s: float = 0.0
    backend_used: str = ""
    cache_hit: bool = False

    @property
    def units(self) -> dict[str, str]:
        """Derived from `metrics` so a unit is never declared in two places."""
        return {name: metric.unit for name, metric in self.metrics.items()}


ParamsT = TypeVar("ParamsT", bound=BaseModel)


class Skill(ABC, Generic[ParamsT]):
    """Base class for every analysis capability."""

    name: ClassVar[str]
    description: ClassVar[str]
    requires: ClassVar[tuple[str, ...]] = ()
    produces: ClassVar[tuple[str, ...]]
    Params: ClassVar[type[BaseModel]]
    version: ClassVar[str] = "1"
    required_capabilities: ClassVar[frozenset[Capability]] = frozenset()

    @abstractmethod
    def run(self, ctx: SkillContext, params: ParamsT) -> SkillResult: ...
