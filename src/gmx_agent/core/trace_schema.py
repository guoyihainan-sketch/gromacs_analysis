"""On-disk run metadata records. No I/O — writers live in `run_directory`."""

from __future__ import annotations

from dataclasses import dataclass

from gmx_agent.core.artifact import Artifact


@dataclass(frozen=True)
class PlanStepRecord:
    skill: str
    requires: tuple[str, ...]
    auto_added: bool
    layer: int
    rationale: str | None = None


@dataclass(frozen=True)
class TraceStep:
    skill: str
    status: str
    backend: str | None
    duration_s: float
    cache_hit: bool
    warnings: list[str]
    artifacts: list[Artifact]
    # Populated only when status is SkillStatus.FAILED.value, via classify()
    # in core/errors.py. Deliberately a dedicated field, not folded into
    # `warnings`: `report.md` renders warnings as their own section, and
    # conflating an error with a warning would corrupt it.
    error: dict[str, str] | None = None
    # Step fingerprint for cache invalidation (FR-ART-3). Not Artifact.fingerprint.
    fingerprint: str = ""
    # Serialized SkillResult.metrics so --resume can reprint a skipped step
    # without re-entering the skill.
    metrics: dict[str, dict[str, object]] | None = None
    # OS pid of the process that ran the step (process-pool worker or parent).
    worker_pid: int | None = None
    # Worker-side trace_id (re-established after IPC) so log lines can join
    # a step without relying on worker_pid alone.
    worker_trace_id: str | None = None


@dataclass(frozen=True)
class TraceRecord:
    trace_id: str
    steps: list[TraceStep]
    resumed_from: str | None = None


@dataclass(frozen=True)
class ManifestRecord:
    trace_id: str
    created_at: str
