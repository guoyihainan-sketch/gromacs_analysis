"""Process-pool execution of a layered skill DAG."""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from gmx_agent.backends.registry import resolve_backend
from gmx_agent.config.settings import Settings
from gmx_agent.core.artifact import Artifact, ArtifactStore, InputFile
from gmx_agent.core.dag import ExecutionPlan
from gmx_agent.core.errors import GmxAgentError, classify
from gmx_agent.core.fingerprint import (
    HASH_MODE_CONTENT,
    HASH_MODE_IDENTITY,
    compute_step_fingerprint,
)
from gmx_agent.core.logging_setup import get_trace_id, set_trace_id
from gmx_agent.core.skill import Skill, SkillContext, SkillResult, SkillStatus
from gmx_agent.skills.registry import get_skill

ExecutorFactory = Callable[[int], ProcessPoolExecutor]


@dataclass(frozen=True)
class WorkerPayload:
    skill_name: str
    params_dict: dict[str, Any]
    trace_id: str
    run_dir: str
    backend_name: str
    settings_dict: dict[str, Any]
    strict_hash: bool
    upstream_artifacts: tuple[Artifact, ...] = ()
    frame_parallel: bool = False
    # Fingerprints of every step already placed in this run so far, keyed
    # by skill name (not pre-filtered to this skill's own `requires`; the
    # worker does that filtering itself -- mirrors `upstream_artifacts`
    # above, which is likewise the whole accumulated set, not per-skill).
    upstream_fingerprints: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class StepExecution:
    skill: str
    result: SkillResult | None
    error: GmxAgentError | None
    duration_s: float
    fingerprint: str
    input_files: tuple[InputFile, ...]
    worker_trace_id: str | None = None
    blocked: bool = False


def default_worker_count(*, step_count: int, workers_override: int | None) -> int:
    cpu = os.cpu_count() or 1
    if workers_override is not None:
        return max(1, workers_override)
    return max(1, min(cpu, step_count))


def _pbc_warnings_before_run(skill: Skill[Any], params: BaseModel, ctx: SkillContext) -> list[str]:
    """The single choke point for the PBC pre-check (see `Skill.pbc_check_inputs`).

    Both execution paths below (`run_skill_in_process` and the process-pool
    worker `_run_skill_worker`) call this immediately before `skill.run()`
    rather than each skill calling `ctx.backend.check_pbc()` itself -- that
    per-skill-call approach is exactly what let `rmsf`/`hbond`/`gyrate`/`pca`
    each independently miss it. Do not add a per-skill call; add/override
    `pbc_check_inputs()` on the skill instead.
    """
    check_inputs = skill.pbc_check_inputs(params)
    if check_inputs is None:
        return []
    topology, trajectory = check_inputs
    return ctx.backend.check_pbc(topology=topology, trajectory=trajectory)


def _run_skill_worker(payload: WorkerPayload) -> StepExecution:
    set_trace_id(payload.trace_id)
    worker_trace_id = get_trace_id()
    start = time.monotonic()
    settings = Settings.model_validate(payload.settings_dict)
    backend = resolve_backend(payload.backend_name)
    skill_cls = get_skill(payload.skill_name)
    params = skill_cls.Params.model_validate(payload.params_dict)
    run_dir = Path(payload.run_dir)
    artifact_store = ArtifactStore()
    for artifact in payload.upstream_artifacts:
        artifact_store.add(artifact)
    skill_ctx = SkillContext(
        backend=backend,
        settings=settings,
        trace_id=payload.trace_id,
        run_dir=run_dir,
        artifacts=artifact_store,
        strict_hash=payload.strict_hash,
        frame_parallel=payload.frame_parallel,
    )
    skill = skill_cls()
    input_files = tuple(skill.describe_inputs(params, strict_hash=payload.strict_hash))
    hash_mode = HASH_MODE_CONTENT if payload.strict_hash else HASH_MODE_IDENTITY
    upstream_fingerprints = {
        dep: payload.upstream_fingerprints[dep]
        for dep in skill_cls.requires
        if dep in payload.upstream_fingerprints
    }
    fingerprint = compute_step_fingerprint(
        input_files=list(input_files),
        params=params,
        skill_version=skill_cls.version,
        backend_name=backend.name,
        hash_mode=hash_mode,
        upstream_fingerprints=upstream_fingerprints,
    )
    try:
        pbc_warnings = _pbc_warnings_before_run(skill, params, skill_ctx)
        result = skill.run(skill_ctx, params)
        result.warnings = [*pbc_warnings, *result.warnings]
        if result.input_files:
            input_files = tuple(result.input_files)
        return StepExecution(
            skill=payload.skill_name,
            result=result,
            error=None,
            duration_s=time.monotonic() - start,
            fingerprint=fingerprint,
            input_files=input_files,
            worker_trace_id=worker_trace_id,
        )
    except Exception as exc:
        return StepExecution(
            skill=payload.skill_name,
            result=None,
            error=classify(exc),
            duration_s=time.monotonic() - start,
            fingerprint=fingerprint,
            input_files=input_files,
            worker_trace_id=worker_trace_id,
        )


def execute_plan_layer(
    layer: Sequence[str],
    *,
    params_by_skill: Mapping[str, BaseModel],
    trace_id: str,
    run_dir: Path,
    backend_name: str,
    settings: Settings,
    strict_hash: bool,
    max_workers: int,
    frame_parallel: bool = False,
    executor_factory: ExecutorFactory | None = None,
    upstream_artifacts: Sequence[Artifact] = (),
    upstream_fingerprints: Mapping[str, str] | None = None,
) -> list[StepExecution]:
    if not layer:
        return []
    settings_dict = settings.model_dump(mode="json")
    payloads = [
        WorkerPayload(
            skill_name=name,
            params_dict=params_by_skill[name].model_dump(mode="json"),
            trace_id=trace_id,
            run_dir=str(run_dir),
            backend_name=backend_name,
            settings_dict=settings_dict,
            strict_hash=strict_hash,
            upstream_artifacts=tuple(upstream_artifacts),
            frame_parallel=frame_parallel,
            upstream_fingerprints=dict(upstream_fingerprints or {}),
        )
        for name in layer
    ]
    factory = executor_factory or (lambda workers: ProcessPoolExecutor(max_workers=workers))
    workers = min(max_workers, len(layer))
    with factory(workers) as executor:
        return list(executor.map(_run_skill_worker, payloads))


def run_skill_in_process(
    skill_cls: type[Skill[Any]],
    params: BaseModel,
    *,
    skill_ctx: SkillContext,
    strict_hash: bool,
    frame_parallel: bool = False,
    upstream_fingerprints: Mapping[str, str] | None = None,
) -> StepExecution:
    """In-process single-skill execution (no process pool)."""
    effective_ctx = SkillContext(
        backend=skill_ctx.backend,
        settings=skill_ctx.settings,
        trace_id=skill_ctx.trace_id,
        run_dir=skill_ctx.run_dir,
        artifacts=skill_ctx.artifacts,
        strict_hash=skill_ctx.strict_hash,
        frame_parallel=frame_parallel,
    )
    start = time.monotonic()
    skill = skill_cls()
    input_files = tuple(skill.describe_inputs(params, strict_hash=strict_hash))
    hash_mode = HASH_MODE_CONTENT if strict_hash else HASH_MODE_IDENTITY
    dep_fingerprints = {
        dep: upstream_fingerprints[dep]
        for dep in skill_cls.requires
        if upstream_fingerprints and dep in upstream_fingerprints
    }
    fingerprint = compute_step_fingerprint(
        input_files=list(input_files),
        params=params,
        skill_version=skill_cls.version,
        backend_name=effective_ctx.backend.name,
        hash_mode=hash_mode,
        upstream_fingerprints=dep_fingerprints,
    )
    try:
        pbc_warnings = _pbc_warnings_before_run(skill, params, effective_ctx)
        result = skill.run(effective_ctx, params)
        result.warnings = [*pbc_warnings, *result.warnings]
        if result.input_files:
            input_files = tuple(result.input_files)
        return StepExecution(
            skill=skill_cls.name,
            result=result,
            error=None,
            duration_s=time.monotonic() - start,
            fingerprint=fingerprint,
            input_files=input_files,
            worker_trace_id=get_trace_id(),
        )
    except Exception as exc:
        return StepExecution(
            skill=skill_cls.name,
            result=None,
            error=classify(exc),
            duration_s=time.monotonic() - start,
            fingerprint=fingerprint,
            input_files=input_files,
            worker_trace_id=get_trace_id(),
        )


def execute_execution_plan(
    plan: ExecutionPlan,
    *,
    params_by_skill: Mapping[str, BaseModel],
    trace_id: str,
    run_dir: Path,
    backend_name: str,
    settings: Settings,
    strict_hash: bool,
    max_workers: int,
    frame_parallel: bool = False,
    executor_factory: ExecutorFactory | None = None,
) -> list[StepExecution]:
    """Run all layers; block downstream steps when a dependency failed.

    Ticket 32 item 1: mirrors `cli/run.py::_execute_plan`'s cross-layer
    accumulation (added by ticket 15 for `fel` consuming `pca`'s artifact) --
    every completed step's `Artifact`s and fingerprint must be handed to
    later layers via `execute_plan_layer(upstream_artifacts=,
    upstream_fingerprints=)`, or any skill with a non-empty `requires` fails
    here (this function backs `gmxa benchmark`, which is why 12/13/08/27 --
    all mutually independent skills -- never tripped this).
    """
    outcomes: list[StepExecution] = []
    failed: set[str] = set()
    requires_by_skill = {step.skill: set(step.requires) for step in plan.steps}
    accumulated_artifacts: list[Artifact] = []
    accumulated_fingerprints: dict[str, str] = {}

    for layer in plan.layers:
        runnable: list[str] = []
        for name in layer:
            deps = requires_by_skill.get(name, set())
            if deps & failed:
                outcomes.append(
                    StepExecution(
                        skill=name,
                        result=None,
                        error=None,
                        duration_s=0.0,
                        fingerprint="",
                        input_files=(),
                        blocked=True,
                    )
                )
                continue
            runnable.append(name)

        if not runnable:
            continue

        layer_outcomes = execute_plan_layer(
            runnable,
            params_by_skill=params_by_skill,
            trace_id=trace_id,
            run_dir=run_dir,
            backend_name=backend_name,
            settings=settings,
            strict_hash=strict_hash,
            max_workers=max_workers,
            frame_parallel=frame_parallel,
            executor_factory=executor_factory,
            upstream_artifacts=tuple(accumulated_artifacts),
            upstream_fingerprints=accumulated_fingerprints,
        )
        for outcome in layer_outcomes:
            outcomes.append(outcome)
            if outcome.error is not None or (
                outcome.result is not None and outcome.result.status == SkillStatus.FAILED
            ):
                failed.add(outcome.skill)
            elif outcome.result is not None:
                accumulated_fingerprints[outcome.skill] = outcome.fingerprint
                accumulated_artifacts.extend(outcome.result.artifacts)
    return outcomes


__all__ = [
    "StepExecution",
    "WorkerPayload",
    "default_worker_count",
    "execute_execution_plan",
    "execute_plan_layer",
    "run_skill_in_process",
]
