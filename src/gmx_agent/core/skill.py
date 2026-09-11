"""The Skill contract: the seam every analysis capability is tested through.

A Skill declares its parameters as a pydantic model (`Params`) so the CLI can
derive options from field declarations instead of duplicating them by hand,
and returns a `SkillResult` that self-certifies the unit of every metric it
reports. Caching, run-directory metadata, and DAG dependencies extend this
contract; the base class still only requires what a skill like `rmsd` needs
to run.

`Skill` is generic in its params type (`Skill[RmsdParams]`, etc.) so a
subclass's `run()` can declare its concrete `Params` type instead of the
wider `BaseModel` the ABC uses -- narrowing is expressed to the type checker
via the type parameter, not by an `assert isinstance(...)` that `python -O`
would strip.
"""

from __future__ import annotations

import statistics
from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import ClassVar, Generic, TypeVar

from pydantic import BaseModel

from gmx_agent.backends.base import Backend
from gmx_agent.config.settings import Settings
from gmx_agent.core.artifact import Artifact, ArtifactStore, InputFile
from gmx_agent.core.capability import Capability
from gmx_agent.core.errors import InternalError, UserInputError


class _SupportsFrameParallelUndeclared:
    """Sentinel: a missing `supports_frame_parallel` declaration is a hard error."""

    def __bool__(self) -> bool:
        raise InternalError("supports_frame_parallel must be declared True or False")


SUPPORTS_FRAME_PARALLEL_UNDECLARED = _SupportsFrameParallelUndeclared()


class SkillStatus(StrEnum):
    OK = "ok"
    FAILED = "failed"
    SKIPPED = "skipped"
    BLOCKED = "blocked"
    # A KeyboardInterrupt/SystemExit hit while this step was running or had
    # not yet started. Deliberately not in `gmx_agent.core.run_serialization`'s
    # `_REUSABLE_STATUSES`: an interrupted step's on-disk artifacts (if any)
    # are not trustworthy, so `--resume` must re-run it rather than reuse it.
    INTERRUPTED = "interrupted"


class MetricKind(StrEnum):
    """How a metric's value should render, without the printer knowing its name."""

    FLOAT = "float"
    COUNT = "count"
    BOOLEAN = "boolean"
    TEXT = "text"


@dataclass(frozen=True)
class Metric:
    """A single reported value: enough type information to render itself.

    `unit` is empty for `COUNT`, `BOOLEAN`, and `TEXT` kinds, whose
    rendering does not need one. `value` is `str` only for `TEXT` (e.g. a
    skill summarizing a list of ranges as prose); every other kind holds a
    `float`.
    """

    value: float | str
    unit: str = ""
    kind: MetricKind = MetricKind.FLOAT

    def render(self) -> str:
        if self.kind is MetricKind.TEXT:
            return str(self.value)
        if self.kind is MetricKind.BOOLEAN:
            return "yes" if self.value else "no"
        if self.kind is MetricKind.COUNT:
            return str(int(self.value))
        return f"{float(self.value):.6f} {self.unit}"


def summary_metrics(
    prefix: str,
    values: Sequence[float],
    *,
    unit: str,
    what: str | None = None,
) -> dict[str, Metric]:
    n = len(values)
    if n == 0:
        if what == "selection":
            raise UserInputError(f"empty selection: no {prefix} values to summarize")
        if what == "trajectory":
            raise UserInputError(f"empty trajectory: no {prefix} values to summarize")
        raise UserInputError(
            f"empty {prefix} series: no values to summarize (empty trajectory or empty selection)"
        )
    return {
        f"{prefix}_mean": Metric(statistics.fmean(values), unit=unit),
        f"{prefix}_max": Metric(max(values), unit=unit),
        f"{prefix}_min": Metric(min(values), unit=unit),
        f"{prefix}_std": Metric(statistics.pstdev(values) if n > 1 else 0.0, unit=unit),
    }


@dataclass(frozen=True)
class PbcCheckInputs:
    """What the orchestrator needs to PBC-check a skill's inputs.

    `selection` carries the atom group the skill will actually analyse, so
    the centre-of-mass criterion in `core/pbc.py` tracks the same atoms the
    skill's numbers come from, and the span criterion has a bounding box to
    measure when the topology's bonds cannot name molecules. The whole system
    is a valid answer here -- the span criterion then groups per molecule --
    but it is the one selection with no such fallback, so whenever coverage
    is short of every connectable atom the check is reported as limited. A
    skill that can name a selection should.
    """

    topology: Path
    trajectory: Path
    selection: str


@dataclass(frozen=True)
class SkillContext:
    """Everything a Skill needs to run that isn't its own parameters.

    Deliberately does NOT carry `trajectory`/`topology` (unlike the PRD's
    sketch): a skill resolves its own inputs from its own `Params` (rmsd's
    `--demo` resolution lives in the skill, not here). Sharing an input
    across skills that both need it is a DAG problem. Likewise, no
    `frame_parallel` and `n_workers` come from CLI `--frame-parallel` and
    `--workers`; skills forward them to `Backend.compute_*`.
    """

    backend: Backend
    settings: Settings
    trace_id: str
    run_dir: Path
    artifacts: ArtifactStore
    strict_hash: bool = False
    frame_parallel: bool = False
    n_workers: int | None = None


@dataclass
class SkillResult:
    skill: str
    status: SkillStatus
    metrics: dict[str, Metric]
    warnings: list[str] = field(default_factory=list)
    duration_s: float = 0.0
    # The run's *configured* default backend (`ctx.backend.name`), not proof
    # that this skill delegated computation to it -- see `Skill.calls_backend`
    # for whether `run()` actually calls a `Backend.compute_*` method.
    backend_used: str = ""
    cache_hit: bool = False
    artifacts: list[Artifact] = field(default_factory=list)
    # Absolute path + identity of every input file this run consumed, for the
    # run directory's manifest. Populated by the skill because only it knows
    # which files it actually resolved (e.g. after --demo resolution).
    input_files: list[InputFile] = field(default_factory=list)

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
    # Frame-level parallel execution is opt-in per skill declaration.
    # The sentinel default is rejected at `register()` so a missing
    # `supports_frame_parallel = True|False` cannot silently inherit.
    supports_frame_parallel: ClassVar[bool] = SUPPORTS_FRAME_PARALLEL_UNDECLARED  # type: ignore[assignment]
    # Whether this skill's `run()` actually calls a `Backend.compute_*`
    # method. `SkillResult.backend_used` always reports `ctx.backend.name`
    # -- the run's *configured* default backend -- even for a skill that
    # never asks that backend to compute anything (`pca` calls MDAnalysis's
    # `PCA` class directly; `fel` only reads an upstream artifact). Without
    # this flag, `backend_used` alone implies every skill's numbers passed
    # through a capability-negotiated backend call, which is false for
    # those two. Default `True`: most skills do call `ctx.backend.compute_*`,
    # so only the exceptions need to override.
    calls_backend: ClassVar[bool] = True

    def describe_inputs(self, params: ParamsT, *, strict_hash: bool = False) -> list[InputFile]:
        """Resolved input identity for the step fingerprint, without computing.

        Default is empty: a skill that has not resolved files yet contributes
        no input identity. Concrete skills override this so the CLI can hash
        a step before deciding whether to skip it.
        """
        return []

    def pbc_check_inputs(self, params: ParamsT) -> PbcCheckInputs | None:
        """Inputs to heuristically PBC-check before `run()` computes.

        Default is `None`: this skill does not itself load a trajectory into
        a `Backend`/MDAnalysis `Universe` -- it only reads an artifact from a
        required upstream skill (see `requires`), and that upstream skill's
        own override already ran this check against the same trajectory when
        it executed. Any skill that resolves its own topology/trajectory and
        calls a `Backend.compute_*` method or builds its own `mda.Universe`
        directly MUST override this. The orchestrator (`core/orchestrator.py`)
        is the single choke point that calls this before every `run()`
        invocation and folds the resulting warnings into `SkillResult`, so
        individual skills must not call `Backend.check_pbc()` themselves.

        `tests/unit/test_pbc_coverage.py` traverses every registered skill
        and fails if `pbc_check_inputs` returns `None` without a non-empty
        `requires`.
        """
        return None

    @abstractmethod
    def run(self, ctx: SkillContext, params: ParamsT) -> SkillResult: ...
