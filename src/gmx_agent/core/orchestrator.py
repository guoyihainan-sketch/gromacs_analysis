"""Process-pool execution of a layered skill DAG."""

from __future__ import annotations

import multiprocessing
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
from gmx_agent.core.errors import BackendError, GmxAgentError, classify
from gmx_agent.core.fingerprint import fingerprint_for_skill_step
from gmx_agent.core.logging_setup import get_trace_id, set_trace_id
from gmx_agent.core.skill import Skill, SkillContext, SkillResult, SkillStatus
from gmx_agent.skills.registry import get_skill

ExecutorFactory = Callable[[int], ProcessPoolExecutor]


class LayerInterrupted(KeyboardInterrupt):
    """Ctrl-C while collecting a process-pool layer.

    ``outcomes`` holds every step already finished plus any sibling that
    completed before the interrupt, so the caller can absorb them before
    re-raising a bare ``KeyboardInterrupt``.
    """

    def __init__(self, outcomes: list[StepExecution]) -> None:
        super().__init__()
        self.outcomes = outcomes


# `forkserver`'s persistent template process is a fresh, single-threaded
# interpreter that does NOT inherit this module's already-imported
# numpy/MDAnalysis/pydantic the way `fork` would. Without preloading, every
# worker forked from the template must import them itself, and -- unlike a
# real fork -- there is no free ride from an already-warm parent.
#
# multiprocessing's own default preload list is `["__main__"]`, which only
# helps by accident: it works for the installed `gmxa` console-script (whose
# `__main__` shim imports this module before any pool runs) but not under
# pytest (whose `__main__` is the test runner, never imports `gmx_agent`) or
# any other embedding. Preloading this module by its real dotted name makes
# the fast path unconditional: imported once into the template, every
# subsequent pool forks from that already-warm state (verified empirically --
# passing `__name__` here instead resolves to `"__main__"` under `python
# script.py` and silently loses the speedup under pytest; the literal dotted
# path is what actually works).
if hasattr(multiprocessing, "set_forkserver_preload"):
    multiprocessing.set_forkserver_preload(["gmx_agent.core.orchestrator"])


@dataclass(frozen=True)
class _WorkerPayload:
    skill_name: str
    params_dict: dict[str, Any]
    trace_id: str
    run_dir: str
    backend_name: str
    settings_dict: dict[str, Any]
    strict_hash: bool
    upstream_artifacts: tuple[Artifact, ...] = ()
    frame_parallel: bool = False
    n_workers: int | None = None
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
    worker_pid: int | None = None


@dataclass(frozen=True)
class PlanExecutionHooks:
    """Optional callbacks for CLI-side progress and logging (no typer/rich in core)."""

    on_step_cached: Callable[[StepExecution], None] | None = None
    on_step_start: Callable[[str], None] | None = None
    on_step_done: Callable[[StepExecution], None] | None = None


StepCachePolicy = Callable[[str, str, tuple[InputFile, ...]], StepExecution | None]


def _default_mp_context() -> multiprocessing.context.BaseContext:
    """Explicit start method for the pool, instead of the platform default.

    `forkserver` avoids the classic fork+OpenMP-thread deadlock: the parent
    has already imported numpy/MDAnalysis (which spin up OpenMP threads)
    before any pool spawns, and `fork` duplicates only the calling thread,
    leaving other threads' locks held forever in the child. `spawn` is the
    fallback if `forkserver` isn't available on this platform -- never
    `fork`, which is the thing being avoided.
    """
    try:
        return multiprocessing.get_context("forkserver")
    except ValueError:
        return multiprocessing.get_context("spawn")


def _terminate_timed_out_pool_workers(executor: ProcessPoolExecutor) -> None:
    """Terminate live pool workers after ``future.result(timeout=...)`` times out.

    CPython's ``ProcessPoolExecutor`` exposes no public future→pid mapping, so
    terminating every live worker is the portable kill switch. Completed
    siblings retain their results in the ``Future`` object, so later
    ``future.result()`` calls still return immediately.
    """
    processes = getattr(executor, "_processes", None)
    if not processes:
        return
    for process in list(processes.values()):
        if process.is_alive():
            process.terminate()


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
    return ctx.backend.check_pbc(
        topology=check_inputs.topology,
        trajectory=check_inputs.trajectory,
        selection=check_inputs.selection,
    )


def _run_skill_worker(payload: _WorkerPayload) -> StepExecution:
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
        n_workers=payload.n_workers,
    )
    skill = skill_cls()
    fingerprint, input_files_list = fingerprint_for_skill_step(
        skill_cls,
        params,
        backend_name=backend.name,
        strict_hash=payload.strict_hash,
        upstream_fingerprints=payload.upstream_fingerprints,
    )
    input_files = tuple(input_files_list)
    worker_pid = os.getpid()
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
            worker_pid=worker_pid,
        )
    except KeyboardInterrupt:
        return StepExecution(
            skill=payload.skill_name,
            result=SkillResult(
                skill=payload.skill_name,
                status=SkillStatus.INTERRUPTED,
                metrics={},
            ),
            error=None,
            duration_s=time.monotonic() - start,
            fingerprint=fingerprint,
            input_files=input_files,
            worker_trace_id=worker_trace_id,
            worker_pid=worker_pid,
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
            worker_pid=worker_pid,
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
    n_workers: int | None = None,
    executor_factory: ExecutorFactory | None = None,
    upstream_artifacts: Sequence[Artifact] = (),
    upstream_fingerprints: Mapping[str, str] | None = None,
    step_timeout_s: float | None = None,
) -> list[StepExecution]:
    if not layer:
        return []
    settings_dict = settings.model_dump(mode="json")
    payloads = [
        _WorkerPayload(
            skill_name=name,
            params_dict=params_by_skill[name].model_dump(mode="json"),
            trace_id=trace_id,
            run_dir=str(run_dir),
            backend_name=backend_name,
            settings_dict=settings_dict,
            strict_hash=strict_hash,
            upstream_artifacts=tuple(upstream_artifacts),
            frame_parallel=frame_parallel,
            n_workers=n_workers,
            upstream_fingerprints=dict(upstream_fingerprints or {}),
        )
        for name in layer
    ]
    factory = executor_factory or (
        lambda workers: ProcessPoolExecutor(max_workers=workers, mp_context=_default_mp_context())
    )
    workers = min(max_workers, len(layer))
    layer_start = time.monotonic()
    with factory(workers) as executor:
        futures = [executor.submit(_run_skill_worker, payload) for payload in payloads]
        # Collect by future in submission order (== `layer` order), not
        # completion order: downstream consumers (`execute_execution_plan`)
        # match outcomes to `layer` positionally.
        # A future's own worker crash (e.g. OOM-killed -> BrokenProcessPool)
        # must only fail that one step, not the whole layer -- otherwise
        # already-completed sibling results in this layer are lost.
        outcomes: list[StepExecution] = []
        try:
            for name, future in zip(layer, futures, strict=True):
                try:
                    if step_timeout_s is not None:
                        outcomes.append(future.result(timeout=step_timeout_s))
                    else:
                        outcomes.append(future.result())
                except TimeoutError as exc:
                    _terminate_timed_out_pool_workers(executor)
                    outcomes.append(
                        StepExecution(
                            skill=name,
                            result=None,
                            error=BackendError(
                                f"Step '{name}' exceeded the per-step timeout of "
                                f"{step_timeout_s}s. Increase --step-timeout, reduce "
                                "input size, or simplify the analysis.",
                                cause=exc,
                            ),
                            duration_s=time.monotonic() - layer_start,
                            fingerprint="",
                            input_files=(),
                        )
                    )
                except Exception as exc:
                    outcomes.append(
                        StepExecution(
                            skill=name,
                            result=None,
                            error=classify(exc),
                            duration_s=time.monotonic() - layer_start,
                            fingerprint="",
                            input_files=(),
                        )
                    )
        except KeyboardInterrupt as exc:
            collected_skills = {outcome.skill for outcome in outcomes}
            for name, future in zip(layer, futures, strict=True):
                if name in collected_skills:
                    continue
                if future.done():
                    try:
                        outcomes.append(future.result(timeout=0))
                    except Exception as sibling_exc:
                        outcomes.append(
                            StepExecution(
                                skill=name,
                                result=None,
                                error=classify(sibling_exc),
                                duration_s=time.monotonic() - layer_start,
                                fingerprint="",
                                input_files=(),
                            )
                        )
                else:
                    outcomes.append(
                        StepExecution(
                            skill=name,
                            result=SkillResult(
                                skill=name,
                                status=SkillStatus.INTERRUPTED,
                                metrics={},
                            ),
                            error=None,
                            duration_s=time.monotonic() - layer_start,
                            fingerprint="",
                            input_files=(),
                        )
                    )
            raise LayerInterrupted(outcomes) from exc
        return outcomes


def run_skill_in_process(
    skill_cls: type[Skill[Any]],
    params: BaseModel,
    *,
    skill_ctx: SkillContext,
    strict_hash: bool,
    frame_parallel: bool = False,
    upstream_fingerprints: Mapping[str, str] | None = None,
) -> StepExecution:
    """In-process single-skill execution (no process pool).

    Per-step timeouts (--step-timeout) cannot be enforced here: a running
    ``skill.run()`` call is plain Python and cannot be interrupted cleanly.
    Callers that set ``step_timeout_s`` route through ``execute_plan_layer``
    instead, even for a single skill.
    """
    effective_ctx = SkillContext(
        backend=skill_ctx.backend,
        settings=skill_ctx.settings,
        trace_id=skill_ctx.trace_id,
        run_dir=skill_ctx.run_dir,
        artifacts=skill_ctx.artifacts,
        strict_hash=skill_ctx.strict_hash,
        frame_parallel=frame_parallel,
        n_workers=skill_ctx.n_workers,
    )
    start = time.monotonic()
    skill = skill_cls()
    fingerprint, input_files_list = fingerprint_for_skill_step(
        skill_cls,
        params,
        backend_name=effective_ctx.backend.name,
        strict_hash=strict_hash,
        upstream_fingerprints=upstream_fingerprints,
    )
    input_files = tuple(input_files_list)
    worker_pid = os.getpid()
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
            worker_pid=worker_pid,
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
            worker_pid=worker_pid,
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
    n_workers: int | None = None,
    executor_factory: ExecutorFactory | None = None,
    step_timeout_s: float | None = None,
    step_cache_policy: StepCachePolicy | None = None,
    hooks: PlanExecutionHooks | None = None,
    use_process_pool: bool = False,
    force_process_pool: bool = False,
    all_input_files: list[InputFile] | None = None,
    outcomes: list[StepExecution] | None = None,
) -> list[StepExecution]:
    """Run all layers; block downstream steps when a dependency failed.

    Single scheduler for both ``gmxa run`` and ``gmxa benchmark``. Cross-layer
    ``Artifact``/fingerprint accumulation, blocked propagation, optional
    resume cache via ``step_cache_policy``, and CLI hooks are all handled here.
    """
    sink = outcomes if outcomes is not None else []
    failed: set[str] = set()
    requires_by_skill = {step.skill: set(step.requires) for step in plan.steps}
    artifact_store = ArtifactStore()
    computed_fingerprints: dict[str, str] = {}

    for layer in plan.layers:
        to_run: list[str] = []
        for name in layer:
            deps = requires_by_skill.get(name, set())
            if deps & failed:
                blocked = StepExecution(
                    skill=name,
                    result=None,
                    error=None,
                    duration_s=0.0,
                    fingerprint="",
                    input_files=(),
                    blocked=True,
                )
                sink.append(blocked)
                if hooks is not None and hooks.on_step_done is not None:
                    hooks.on_step_done(blocked)
                continue

            skill_cls = get_skill(name)
            params = params_by_skill[name]
            upstream_fingerprints = {
                dep: computed_fingerprints[dep] for dep in deps if dep in computed_fingerprints
            }
            fingerprint, input_files_list = fingerprint_for_skill_step(
                skill_cls,
                params,
                backend_name=backend_name,
                strict_hash=strict_hash,
                upstream_fingerprints=upstream_fingerprints,
            )
            input_files = tuple(input_files_list)
            computed_fingerprints[name] = fingerprint

            cached: StepExecution | None = None
            if step_cache_policy is not None:
                cached = step_cache_policy(name, fingerprint, input_files)
            if cached is not None:
                if hooks is not None and hooks.on_step_cached is not None:
                    hooks.on_step_cached(cached)
                sink.append(cached)
                if all_input_files is not None:
                    all_input_files.extend(input_files)
                if cached.result is not None:
                    for artifact in cached.result.artifacts:
                        artifact_store.add(artifact)
                if hooks is not None and hooks.on_step_done is not None:
                    hooks.on_step_done(cached)
                continue

            to_run.append(name)

        if not to_run:
            continue

        def _absorb_step_outcome(step_outcome: StepExecution) -> None:
            sink.append(step_outcome)
            if all_input_files is not None and step_outcome.input_files:
                all_input_files.extend(step_outcome.input_files)
            if step_outcome.blocked:
                return
            if step_outcome.error is not None or (
                step_outcome.result is not None and step_outcome.result.status == SkillStatus.FAILED
            ):
                failed.add(step_outcome.skill)
            if step_outcome.result is not None:
                for artifact in step_outcome.result.artifacts:
                    artifact_store.add(artifact)
            if hooks is not None and hooks.on_step_done is not None:
                hooks.on_step_done(step_outcome)

        use_pool = (
            force_process_pool
            or (use_process_pool and len(to_run) > 1)
            or (step_timeout_s is not None and len(to_run) >= 1)
        )
        if use_pool:
            for skill_name in to_run:
                if hooks is not None and hooks.on_step_start is not None:
                    hooks.on_step_start(skill_name)
            try:
                layer_outcomes = execute_plan_layer(
                    to_run,
                    params_by_skill=params_by_skill,
                    trace_id=trace_id,
                    run_dir=run_dir,
                    backend_name=backend_name,
                    settings=settings,
                    strict_hash=strict_hash,
                    max_workers=max_workers,
                    frame_parallel=frame_parallel,
                    n_workers=n_workers,
                    executor_factory=executor_factory,
                    upstream_artifacts=tuple(artifact_store.all()),
                    upstream_fingerprints=computed_fingerprints,
                    step_timeout_s=step_timeout_s,
                )
            except LayerInterrupted as exc:
                for step_outcome in exc.outcomes:
                    _absorb_step_outcome(step_outcome)
                raise KeyboardInterrupt from exc
            for step_outcome in layer_outcomes:
                _absorb_step_outcome(step_outcome)
        else:
            skill_ctx = SkillContext(
                backend=resolve_backend(backend_name),
                settings=settings,
                trace_id=trace_id,
                run_dir=run_dir,
                artifacts=artifact_store,
                strict_hash=strict_hash,
                frame_parallel=frame_parallel,
                n_workers=n_workers,
            )
            for skill_name in to_run:
                if hooks is not None and hooks.on_step_start is not None:
                    hooks.on_step_start(skill_name)
                skill_cls = get_skill(skill_name)
                step_outcome = run_skill_in_process(
                    skill_cls,
                    params_by_skill[skill_name],
                    skill_ctx=skill_ctx,
                    strict_hash=strict_hash,
                    frame_parallel=frame_parallel,
                    upstream_fingerprints=computed_fingerprints,
                )
                _absorb_step_outcome(step_outcome)

    return sink


__all__ = [
    "LayerInterrupted",
    "PlanExecutionHooks",
    "StepCachePolicy",
    "StepExecution",
    "default_worker_count",
    "execute_execution_plan",
    "execute_plan_layer",
    "run_skill_in_process",
]
