"""Process-pool execution of a layered skill DAG."""

from __future__ import annotations

import multiprocessing
import os
import signal
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeoutError
from concurrent.futures.process import BrokenProcessPool
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Self

from pydantic import BaseModel

from gmx_agent.backends.base import Backend
from gmx_agent.backends.registry import resolve_backend
from gmx_agent.config.settings import Settings
from gmx_agent.core.artifact import Artifact, ArtifactStore, InputFile
from gmx_agent.core.dag import ExecutionPlan
from gmx_agent.core.errors import (
    GmxAgentError,
    InternalError,
    ProcessPoolBrokenError,
    StepTimeoutError,
    classify,
)
from gmx_agent.core.fingerprint import fingerprint_for_skill_step
from gmx_agent.core.logging_setup import configure_logging, get_trace_id, set_trace_id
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
    fingerprint: str = ""
    input_files: tuple[InputFile, ...] = ()
    pbc_warnings: tuple[str, ...] | None = None
    step_timeout_s: float | None = None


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


@dataclass(frozen=True)
class PlanExecutionRequest:
    """Keyword arguments for ``execute_execution_plan``, bundled for the runner."""

    plan: ExecutionPlan
    params_by_skill: Mapping[str, BaseModel]
    trace_id: str
    run_dir: Path
    backend_name: str
    settings: Settings
    strict_hash: bool
    max_workers: int
    frame_parallel: bool = False
    n_workers: int | None = None
    executor_factory: ExecutorFactory | None = None
    step_timeout_s: float | None = None
    step_cache_policy: StepCachePolicy | None = None
    hooks: PlanExecutionHooks | None = None
    use_process_pool: bool = False
    force_process_pool: bool = False
    all_input_files: list[InputFile] | None = None
    outcomes: list[StepExecution] | None = None


@dataclass
class PlanRunState:
    """Mutable bookkeeping for one ``execute_execution_plan`` call."""

    failed: set[str] = field(default_factory=set)
    artifact_store: ArtifactStore = field(default_factory=ArtifactStore)
    computed_fingerprints: dict[str, str] = field(default_factory=dict)
    computed_input_files: dict[str, tuple[InputFile, ...]] = field(default_factory=dict)
    sink: list[StepExecution] = field(default_factory=list)
    all_input_files: list[InputFile] | None = None
    hooks: PlanExecutionHooks | None = None

    def absorb(self, outcome: StepExecution) -> None:
        self.sink.append(outcome)
        if self.all_input_files is not None and outcome.input_files:
            self.all_input_files.extend(outcome.input_files)
        if outcome.blocked:
            return
        if outcome.error is not None or (
            outcome.result is not None
            and outcome.result.status in {SkillStatus.FAILED, SkillStatus.INTERRUPTED}
        ):
            self.failed.add(outcome.skill)
        if outcome.result is not None:
            for artifact in outcome.result.artifacts:
                self.artifact_store.add(artifact)
        if self.hooks is not None and self.hooks.on_step_done is not None:
            self.hooks.on_step_done(outcome)

    def mark_blocked(self, name: str) -> StepExecution:
        blocked = StepExecution(
            skill=name,
            result=None,
            error=None,
            duration_s=0.0,
            fingerprint="",
            input_files=(),
            blocked=True,
        )
        # Scheduling treats blocked as failed so grandchildren
        # (C depending on B) do not run after B was skipped.
        self.failed.add(name)
        self.sink.append(blocked)
        if self.hooks is not None and self.hooks.on_step_done is not None:
            self.hooks.on_step_done(blocked)
        return blocked


class _PoolLifecycle:
    """One process pool for a plan: acquire lazily, drop only when poisoned."""

    def __init__(self, factory: ExecutorFactory, max_workers: int) -> None:
        self.pool: ProcessPoolExecutor | None = None
        self.factory = factory
        self.max_workers = max_workers

    def acquire(self) -> ProcessPoolExecutor:
        if self.pool is None:
            self.pool = self.factory(self.max_workers)
        return self.pool

    def drop(self) -> None:
        # Only rebuild after timeout/BrokenProcessPool so a healthy
        # plan still keeps one pool (and forkserver preload) for
        # every remaining layer. Wait so acquire() does not open a
        # second full max_workers set while old workers are exiting.
        if self.pool is None:
            return
        self.pool.shutdown(wait=True, cancel_futures=True)
        self.pool = None

    def close(self) -> None:
        if self.pool is None:
            return
        self.pool.shutdown(wait=True)
        self.pool = None

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        *_exc: object,
    ) -> None:
        if exc_type is not None and issubclass(exc_type, KeyboardInterrupt):
            if self.pool is None:
                return
            self.pool.shutdown(wait=False, cancel_futures=True)
            self.pool = None
            return
        self.close()


def _default_mp_context() -> multiprocessing.context.BaseContext:
    """Explicit start method for the pool, instead of the platform default.

    `forkserver` avoids the classic fork+OpenMP-thread deadlock: the parent
    has already imported numpy/MDAnalysis (which spin up OpenMP threads)
    before any pool spawns, and `fork` duplicates only the calling thread,
    leaving other threads' locks held forever in the child. `spawn` is the
    fallback if `forkserver` isn't available on this platform -- never
    `fork`, which is the thing being avoided.

    `forkserver`'s persistent template process is a fresh, single-threaded
    interpreter that does NOT inherit this module's already-imported
    numpy/MDAnalysis/pydantic the way `fork` would. Without preloading, every
    worker forked from the template must import them itself, and -- unlike a
    real fork -- there is no free ride from an already-warm parent.

    multiprocessing's own default preload list is `["__main__"]`, which only
    helps by accident: it works for the installed `gmxa` console-script (whose
    `__main__` shim imports this module before any pool runs) but not under
    pytest (whose `__main__` is the test runner, never imports `gmx_agent`) or
    any other embedding. Preloading this module by its real dotted name makes
    the fast path unconditional: imported once into the template, every
    subsequent pool forks from that already-warm state (verified empirically --
    passing `__name__` here instead resolves to `"__main__"` under `python
    script.py` and silently loses the speedup under pytest; the literal dotted
    path is what actually works).
    """
    if hasattr(multiprocessing, "set_forkserver_preload"):
        multiprocessing.set_forkserver_preload(["gmx_agent.core.orchestrator"])
    try:
        return multiprocessing.get_context("forkserver")
    except ValueError:
        return multiprocessing.get_context("spawn")


def _step_timeout_message(skill_name: str, timeout_s: float) -> str:
    return (
        f"Step '{skill_name}' exceeded the per-step timeout of "
        f"{timeout_s}s. Increase --step-timeout, reduce "
        "input size, or simplify the analysis."
    )


@contextmanager
def _worker_step_timeout(skill_name: str, timeout_s: float | None) -> Iterator[None]:
    """Enforce ``--step-timeout`` inside this worker via POSIX SIGALRM.

    ``setitimer``/``SIGALRM`` fire on this process's main thread, which is
    where ``skill.run()`` executes (worker or in-process). POSIX-oriented
    (CI is Linux). A single GIL-releasing native call may overshoot until
    it returns; pooled callers also use a parent ``future.result`` deadline.
    """
    if timeout_s is None or not hasattr(signal, "setitimer") or not hasattr(signal, "SIGALRM"):
        yield
        return

    def _on_alarm(_signum: int, _frame: object) -> None:
        raise StepTimeoutError(_step_timeout_message(skill_name, timeout_s))

    previous = signal.signal(signal.SIGALRM, _on_alarm)
    signal.setitimer(signal.ITIMER_REAL, timeout_s)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0.0)
        signal.signal(signal.SIGALRM, previous)


def _step_broke_process_pool(outcome: StepExecution) -> bool:
    """True when this step left the shared ProcessPoolExecutor unusable.

    SIGALRM timeouts stay in-process as ``StepTimeoutError`` and do not
    poison the pool. ``BrokenProcessPool`` is classified as
    ``ProcessPoolBrokenError`` in the parent; do not read ``__cause__``
    (pickle drops it).
    """
    return isinstance(outcome.error, ProcessPoolBrokenError)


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


def _pbc_cache_key(topology: Path, trajectory: Path, selection: str) -> tuple[str, str, str]:
    return (str(topology.resolve()), str(trajectory.resolve()), selection)


def memoized_pbc_warnings(
    skill: Skill[Any],
    params: BaseModel,
    backend: Backend,
    cache: dict[tuple[str, str, str], list[str]],
) -> list[str]:
    """PBC pre-check once per unique (topology, trajectory, selection)."""
    check_inputs = skill.pbc_check_inputs(params)
    if check_inputs is None:
        return []
    key = _pbc_cache_key(check_inputs.topology, check_inputs.trajectory, check_inputs.selection)
    cached = cache.get(key)
    if cached is None:
        cached = backend.check_pbc(
            topology=check_inputs.topology,
            trajectory=check_inputs.trajectory,
            selection=check_inputs.selection,
        )
        cache[key] = cached
    return list(cached)


def _run_skill_worker(payload: _WorkerPayload) -> StepExecution:
    set_trace_id(payload.trace_id)
    worker_trace_id = get_trace_id()
    start = time.monotonic()
    settings = Settings.model_validate(payload.settings_dict)
    configure_logging(settings)
    backend = resolve_backend(payload.backend_name, settings=settings)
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
    fingerprint = payload.fingerprint
    input_files = payload.input_files
    worker_pid = os.getpid()
    try:
        with _worker_step_timeout(payload.skill_name, payload.step_timeout_s):
            if payload.pbc_warnings is not None:
                pbc_warnings = list(payload.pbc_warnings)
            else:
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
    executor: ProcessPoolExecutor | None = None,
    upstream_artifacts: Sequence[Artifact] = (),
    upstream_fingerprints: Mapping[str, str] | None = None,
    fingerprints_by_skill: Mapping[str, str] | None = None,
    input_files_by_skill: Mapping[str, tuple[InputFile, ...]] | None = None,
    pbc_warnings_by_skill: Mapping[str, Sequence[str]] | None = None,
    step_timeout_s: float | None = None,
) -> list[StepExecution]:
    if not layer:
        return []
    settings_dict = settings.model_dump(mode="json")
    payloads: list[_WorkerPayload] = []
    for name in layer:
        fingerprint = ""
        input_files: tuple[InputFile, ...] = ()
        if fingerprints_by_skill is not None and name in fingerprints_by_skill:
            fingerprint = fingerprints_by_skill[name]
            if input_files_by_skill is not None and name in input_files_by_skill:
                input_files = input_files_by_skill[name]
        else:
            skill_cls = get_skill(name)
            fingerprint, input_files_list = fingerprint_for_skill_step(
                skill_cls,
                params_by_skill[name],
                backend_name=backend_name,
                strict_hash=strict_hash,
                upstream_fingerprints=upstream_fingerprints,
            )
            input_files = tuple(input_files_list)
        pbc_warnings: tuple[str, ...] | None = None
        if pbc_warnings_by_skill is not None and name in pbc_warnings_by_skill:
            pbc_warnings = tuple(pbc_warnings_by_skill[name])
        payloads.append(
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
                fingerprint=fingerprint,
                input_files=input_files,
                pbc_warnings=pbc_warnings,
                step_timeout_s=step_timeout_s,
            )
        )
    factory = executor_factory or (
        lambda workers: ProcessPoolExecutor(max_workers=workers, mp_context=_default_mp_context())
    )
    workers = min(max_workers, len(layer))
    layer_start = time.monotonic()
    owns_executor = executor is None
    if owns_executor:
        executor = factory(workers)
    assert executor is not None

    def _collect(active: ProcessPoolExecutor) -> list[StepExecution]:
        futures = [active.submit(_run_skill_worker, payload) for payload in payloads]
        # Collect by future in submission order (== `layer` order), not
        # completion order: downstream consumers (`execute_execution_plan`)
        # match outcomes to `layer` positionally.
        # A future's own worker crash (e.g. OOM-killed -> BrokenProcessPool)
        # must only fail that one step, not the whole layer -- otherwise
        # already-completed sibling results in this layer are lost.
        outcomes: list[StepExecution] = []
        try:
            for name, future, payload in zip(layer, futures, payloads, strict=True):
                try:
                    # Worker SIGALRM is the preferred interrupt. Parent
                    # wait is the backstop when a native call holds the
                    # worker past the alarm (numpy/LAPACK). Do not cancel
                    # the pool here — that SIGTERMs in-flight siblings.
                    outcomes.append(future.result(timeout=step_timeout_s))
                except FuturesTimeoutError:
                    outcomes.append(
                        StepExecution(
                            skill=name,
                            result=None,
                            error=StepTimeoutError(
                                _step_timeout_message(name, step_timeout_s or 0.0)
                            ),
                            duration_s=time.monotonic() - layer_start,
                            fingerprint=payload.fingerprint,
                            input_files=payload.input_files,
                        )
                    )
                except Exception as exc:
                    outcomes.append(
                        StepExecution(
                            skill=name,
                            result=None,
                            error=classify(exc),
                            duration_s=time.monotonic() - layer_start,
                            fingerprint=payload.fingerprint,
                            input_files=payload.input_files,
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

    if owns_executor:
        with executor:
            return _collect(executor)
    return _collect(executor)


def run_skill_in_process(
    skill_cls: type[Skill[Any]],
    params: BaseModel,
    *,
    skill_ctx: SkillContext,
    strict_hash: bool,
    frame_parallel: bool = False,
    upstream_fingerprints: Mapping[str, str] | None = None,
    fingerprint: str | None = None,
    input_files: tuple[InputFile, ...] | None = None,
    pbc_warnings: Sequence[str] | None = None,
    step_timeout_s: float | None = None,
) -> StepExecution:
    """In-process single-skill execution (no process pool).

    ``step_timeout_s`` uses the same POSIX SIGALRM helper as workers. Native
    calls that release the GIL can overshoot until they return.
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
    if fingerprint is None or input_files is None:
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
        if pbc_warnings is None:
            pbc_warnings = _pbc_warnings_before_run(skill, params, effective_ctx)
        pbc_warnings = list(pbc_warnings)
        with _worker_step_timeout(skill_cls.name, step_timeout_s):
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


def _default_executor_factory(workers: int) -> ProcessPoolExecutor:
    return ProcessPoolExecutor(max_workers=workers, mp_context=_default_mp_context())


def _partition_layer(
    layer: Sequence[str],
    state: PlanRunState,
    *,
    requires_by_skill: Mapping[str, set[str]],
    params_by_skill: Mapping[str, BaseModel],
    backend_name: str,
    strict_hash: bool,
    step_cache_policy: StepCachePolicy | None,
    backend: Backend | None = None,
    pbc_cache: dict[tuple[str, str, str], list[str]] | None = None,
    pbc_warnings_by_skill: dict[str, list[str]] | None = None,
) -> tuple[list[str], list[StepExecution]]:
    """Split a layer into runnable names and already-resolved outcomes.

    Blocked / cached / PBC-failed steps are applied onto ``state`` here so a
    later layer sees C1 ``failed`` without a process pool.
    """
    to_run: list[str] = []
    resolved: list[StepExecution] = []
    hooks = state.hooks
    for name in layer:
        deps = requires_by_skill.get(name, set())
        if deps & state.failed:
            resolved.append(state.mark_blocked(name))
            continue

        skill_cls = get_skill(name)
        params = params_by_skill[name]
        upstream_fingerprints = {
            dep: state.computed_fingerprints[dep]
            for dep in deps
            if dep in state.computed_fingerprints
        }
        fingerprint, input_files_list = fingerprint_for_skill_step(
            skill_cls,
            params,
            backend_name=backend_name,
            strict_hash=strict_hash,
            upstream_fingerprints=upstream_fingerprints,
        )
        input_files = tuple(input_files_list)
        state.computed_fingerprints[name] = fingerprint
        state.computed_input_files[name] = input_files

        cached: StepExecution | None = None
        if step_cache_policy is not None:
            cached = step_cache_policy(name, fingerprint, input_files)
        if cached is not None:
            if hooks is not None and hooks.on_step_cached is not None:
                hooks.on_step_cached(cached)
            state.sink.append(cached)
            if state.all_input_files is not None:
                state.all_input_files.extend(input_files)
            if cached.result is not None:
                for artifact in cached.result.artifacts:
                    state.artifact_store.add(artifact)
            if hooks is not None and hooks.on_step_done is not None:
                hooks.on_step_done(cached)
            resolved.append(cached)
            continue

        if backend is None or pbc_cache is None or pbc_warnings_by_skill is None:
            raise InternalError("PBC partition requires backend and caches")
        try:
            pbc_warnings_by_skill[name] = memoized_pbc_warnings(
                skill_cls(),
                params,
                backend,
                pbc_cache,
            )
        except Exception as exc:
            failed = StepExecution(
                skill=name,
                result=None,
                error=classify(exc),
                duration_s=0.0,
                fingerprint=fingerprint,
                input_files=input_files,
            )
            state.absorb(failed)
            resolved.append(failed)
            continue

        to_run.append(name)
    return to_run, resolved


def _notify_step_start(hooks: PlanExecutionHooks | None, skill_name: str) -> None:
    if hooks is not None and hooks.on_step_start is not None:
        hooks.on_step_start(skill_name)


def _run_pooled_layer(
    request: PlanExecutionRequest,
    state: PlanRunState,
    pool_life: _PoolLifecycle,
    to_run: list[str],
    pbc_warnings_by_skill: Mapping[str, Sequence[str]],
) -> None:
    for skill_name in to_run:
        _notify_step_start(request.hooks, skill_name)

    def _submit(active: ProcessPoolExecutor, layer_skills: list[str]) -> list[StepExecution]:
        return execute_plan_layer(
            layer_skills,
            params_by_skill=request.params_by_skill,
            trace_id=request.trace_id,
            run_dir=request.run_dir,
            backend_name=request.backend_name,
            settings=request.settings,
            strict_hash=request.strict_hash,
            max_workers=request.max_workers,
            frame_parallel=request.frame_parallel,
            n_workers=request.n_workers,
            executor=active,
            upstream_artifacts=tuple(state.artifact_store.all()),
            upstream_fingerprints=state.computed_fingerprints,
            fingerprints_by_skill=state.computed_fingerprints,
            input_files_by_skill=state.computed_input_files,
            pbc_warnings_by_skill=pbc_warnings_by_skill,
            step_timeout_s=request.step_timeout_s,
        )

    try:
        try:
            layer_outcomes = _submit(pool_life.acquire(), to_run)
        except BrokenProcessPool:
            pool_life.drop()
            layer_outcomes = _submit(pool_life.acquire(), to_run)
    except LayerInterrupted as exc:
        for step_outcome in exc.outcomes:
            state.absorb(step_outcome)
        raise KeyboardInterrupt from exc
    for step_outcome in layer_outcomes:
        state.absorb(step_outcome)
    if any(_step_broke_process_pool(step_outcome) for step_outcome in layer_outcomes):
        pool_life.drop()


def _run_in_process_layer(
    request: PlanExecutionRequest,
    state: PlanRunState,
    backend: Backend,
    to_run: list[str],
    pbc_warnings_by_skill: Mapping[str, Sequence[str]],
) -> None:
    skill_ctx = SkillContext(
        backend=backend,
        settings=request.settings,
        trace_id=request.trace_id,
        run_dir=request.run_dir,
        artifacts=state.artifact_store,
        strict_hash=request.strict_hash,
        frame_parallel=request.frame_parallel,
        n_workers=request.n_workers,
    )
    for skill_name in to_run:
        _notify_step_start(request.hooks, skill_name)
        skill_cls = get_skill(skill_name)
        step_outcome = run_skill_in_process(
            skill_cls,
            request.params_by_skill[skill_name],
            skill_ctx=skill_ctx,
            strict_hash=request.strict_hash,
            frame_parallel=request.frame_parallel,
            upstream_fingerprints=state.computed_fingerprints,
            fingerprint=state.computed_fingerprints[skill_name],
            input_files=state.computed_input_files[skill_name],
            pbc_warnings=pbc_warnings_by_skill[skill_name],
            step_timeout_s=request.step_timeout_s,
        )
        state.absorb(step_outcome)


def _execute_execution_plan(request: PlanExecutionRequest) -> list[StepExecution]:
    state = PlanRunState(
        sink=request.outcomes if request.outcomes is not None else [],
        all_input_files=request.all_input_files,
        hooks=request.hooks,
    )
    requires_by_skill = {step.skill: set(step.requires) for step in request.plan.steps}
    backend = resolve_backend(request.backend_name, settings=request.settings)
    pbc_cache: dict[tuple[str, str, str], list[str]] = {}
    pbc_warnings_by_skill: dict[str, list[str]] = {}
    factory = request.executor_factory or _default_executor_factory
    with _PoolLifecycle(factory, request.max_workers) as pool_life:
        for layer in request.plan.layers:
            to_run, _resolved = _partition_layer(
                layer,
                state,
                requires_by_skill=requires_by_skill,
                params_by_skill=request.params_by_skill,
                backend_name=request.backend_name,
                strict_hash=request.strict_hash,
                step_cache_policy=request.step_cache_policy,
                backend=backend,
                pbc_cache=pbc_cache,
                pbc_warnings_by_skill=pbc_warnings_by_skill,
            )
            if not to_run:
                continue
            use_pool = request.force_process_pool or (request.use_process_pool and len(to_run) > 1)
            if use_pool:
                _run_pooled_layer(request, state, pool_life, to_run, pbc_warnings_by_skill)
            else:
                _run_in_process_layer(request, state, backend, to_run, pbc_warnings_by_skill)
    return state.sink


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
    return _execute_execution_plan(
        PlanExecutionRequest(
            plan=plan,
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
            step_timeout_s=step_timeout_s,
            step_cache_policy=step_cache_policy,
            hooks=hooks,
            use_process_pool=use_process_pool,
            force_process_pool=force_process_pool,
            all_input_files=all_input_files,
            outcomes=outcomes,
        )
    )


__all__ = [
    "LayerInterrupted",
    "PlanExecutionHooks",
    "PlanExecutionRequest",
    "PlanRunState",
    "StepCachePolicy",
    "StepExecution",
    "default_worker_count",
    "execute_execution_plan",
    "execute_plan_layer",
    "memoized_pbc_warnings",
    "run_skill_in_process",
]
