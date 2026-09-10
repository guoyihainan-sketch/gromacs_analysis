"""Speedup benchmark for gmx-agent's two parallel execution axes.

This module measures wall-clock time; it does not implement or modify any
parallelism itself. It calls exactly two existing entry points:

* Cross-task parallelism: `core.orchestrator.execute_execution_plan`,
  which fans multiple independent skills out across a `ProcessPoolExecutor`
  sized by its `max_workers` argument.
* Frame-level parallelism: `Backend.compute_rmsd`/`compute_hbonds`/
  `compute_gyrate`'s own `frame_parallel`/`n_workers` keyword arguments. This
  benchmark calls the `Backend` directly rather than through a `Skill.run()`.
  CLI `--workers` fills `SkillContext.n_workers` on the skill path; here the
  same keyword is the lever for a controlled degree of parallelism.

Every measurement below runs against the bundled MDAnalysis AdK test
trajectory (the same PSF/DCD every skill's own `--demo` flag resolves to),
so `gmxa benchmark` works with no GROMACS, no user-supplied data, and no
network access -- the same guarantee the rest of the CLI already makes.
"""

from __future__ import annotations

import os
import statistics
import tempfile
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from gmx_agent.backends.resolution import resolve_run_backend
from gmx_agent.config.settings import Settings, load_settings
from gmx_agent.core.dag import ExecutionPlan, build_execution_plan
from gmx_agent.core.errors import InternalError, UserInputError
from gmx_agent.core.input_resolution import resolve_demo_trajectory_files
from gmx_agent.core.logging_setup import set_trace_id
from gmx_agent.core.orchestrator import execute_execution_plan
from gmx_agent.core.params import build_params_for_skills
from gmx_agent.skills.registry import get_skill

DEFAULT_CROSS_TASK_SKILLS: tuple[str, ...] = ("rmsd", "rmsf", "gyrate", "hbond")
DEFAULT_WORKER_VALUES: tuple[int, ...] = (1, 2, 4)
DEFAULT_REPEATS = 3
STATISTIC_NAME = "median"

# Skills whose backend method exposes the `frame_parallel`/`n_workers`
# keywords this benchmark drives directly (see module docstring). Kept as
# its own mapping rather than reusing the frame-parallel support matrix
# guard test 1:1: that matrix lives in test code, and a skill
# could in principle support frame parallelism through a backend method
# this benchmark does not yet know how to call generically (differing
# positional signatures below already need a per-skill branch).
FRAME_PARALLEL_BACKEND_METHODS: dict[str, str] = {
    "rmsd": "compute_rmsd",
    "hbond": "compute_hbonds",
    "gyrate": "compute_gyrate",
}

_DEMO_SELECTION = "protein and name CA"


def select_frame_parallel_skill(skills: Sequence[str]) -> str | None:
    """First skill in `skills` this benchmark can drive on the frame-parallel
    axis, or `None` when none of them are (e.g. `--skills rmsf,pca`).
    """
    for name in skills:
        skill_cls = get_skill(name)
        if skill_cls.supports_frame_parallel and name in FRAME_PARALLEL_BACKEND_METHODS:
            return name
    return None


@dataclass(frozen=True)
class EnvironmentInfo:
    """The benchmark's own execution environment, so its numbers are explicable."""

    cpu_count: int | None
    memory_bytes: int | None
    n_frames: int | None
    n_atoms: int | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "cpu_count": self.cpu_count,
            "memory_bytes": self.memory_bytes,
            "n_frames": self.n_frames,
            "n_atoms": self.n_atoms,
        }


def _demo_trajectory_shape() -> tuple[int | None, int | None]:
    try:
        import MDAnalysis as mda  # noqa: N813 -- MDAnalysis's own documented import convention
        from MDAnalysis.tests.datafiles import DCD, PSF
    except ImportError:
        return None, None
    universe = mda.Universe(str(PSF), str(DCD))
    return universe.trajectory.n_frames, len(universe.atoms)


def _system_memory_bytes() -> int | None:
    """Best-effort total physical memory from the standard library alone.

    POSIX exposes this via `os.sysconf`; no new dependency is introduced to
    read more (e.g. `psutil`). Returns `None` on any platform or sandbox
    where these `sysconf` names are unavailable, rather than guessing.
    """
    try:
        page_size = os.sysconf("SC_PAGE_SIZE")
        page_count = os.sysconf("SC_PHYS_PAGES")
    except (ValueError, OSError, AttributeError):
        return None
    if page_size <= 0 or page_count <= 0:
        return None
    return page_size * page_count


def collect_environment_info() -> EnvironmentInfo:
    n_frames, n_atoms = _demo_trajectory_shape()
    return EnvironmentInfo(
        cpu_count=os.cpu_count(),
        memory_bytes=_system_memory_bytes(),
        n_frames=n_frames,
        n_atoms=n_atoms,
    )


@dataclass(frozen=True)
class BenchmarkPoint:
    workers: int
    duration_s: float
    samples_s: tuple[float, ...]
    speedup: float


@dataclass(frozen=True)
class DimensionResult:
    label: str
    subject: str
    points: tuple[BenchmarkPoint, ...]


def _representative_duration(samples: Sequence[float]) -> float:
    """Median of repeated wall-clock samples.

    Median (not mean) so a single slow repeat -- OS scheduling jitter, a
    cold page cache -- does not pull the reported duration toward it the
    way a mean would; and not "best of N", which would silently discard
    the very variance a caller benchmarking real speedup needs to see.
    """
    return statistics.median(samples)


def build_dimension_result(
    *,
    label: str,
    subject: str,
    worker_values: Sequence[int],
    duration_samples: Sequence[Sequence[float]],
) -> DimensionResult:
    if len(worker_values) != len(duration_samples):
        raise InternalError("worker_values and duration_samples must be the same length")
    medians = [_representative_duration(samples) for samples in duration_samples]
    try:
        baseline_index = next(i for i, workers in enumerate(worker_values) if workers == 1)
    except StopIteration as exc:
        listed = ",".join(str(workers) for workers in worker_values)
        raise UserInputError(
            f"--workers must include 1 (the serial baseline); got {listed}"
        ) from exc
    baseline = medians[baseline_index]
    points = tuple(
        BenchmarkPoint(
            workers=workers,
            duration_s=median,
            samples_s=tuple(samples),
            speedup=(baseline / median) if median > 0 else float("inf"),
        )
        for workers, median, samples in zip(worker_values, medians, duration_samples, strict=True)
    )
    return DimensionResult(label=label, subject=subject, points=points)


def _durations_after_warmup(
    repeats: int,
    run_once: Callable[[], None],
    *,
    clock: Callable[[], float] = time.perf_counter,
) -> list[float]:
    """Time `repeats` runs after discarding one untimed warmup.

    Cross-task measurement calls `execute_execution_plan` with
    `force_process_pool=True`, which creates and tears down a process
    pool on every call. The discarded run pays for a cold pool (and
    import/page-cache effects) so those costs are not a timing sample.
    """
    run_once()
    samples: list[float] = []
    for _ in range(repeats):
        start = clock()
        run_once()
        samples.append(clock() - start)
    return samples


def _fresh_trace_id() -> str:
    return uuid.uuid4().hex[:12]


def _resolved_backend_name(settings: Settings, skills: Sequence[str]) -> str:
    required = frozenset().union(*(get_skill(name).required_capabilities for name in skills))
    return resolve_run_backend(
        settings.default_backend,
        prefer_gmx=settings.prefer_gmx,
        required_capabilities=required,
    ).backend.name


def _measure_cross_task_samples(
    plan: ExecutionPlan,
    params_by_skill: dict[str, BaseModel],
    *,
    workers: int,
    repeats: int,
    settings: Settings,
    backend_name: str,
) -> list[float]:
    def run_once() -> None:
        trace_id = _fresh_trace_id()
        set_trace_id(trace_id)
        with tempfile.TemporaryDirectory(prefix="gmxa-benchmark-cross-task-") as tmp_dir:
            execute_execution_plan(
                plan,
                params_by_skill=params_by_skill,
                trace_id=trace_id,
                run_dir=Path(tmp_dir),
                backend_name=backend_name,
                settings=settings,
                strict_hash=False,
                max_workers=workers,
                force_process_pool=True,
            )

    return _durations_after_warmup(repeats, run_once)


def run_cross_task_dimension(
    skills: Sequence[str],
    worker_values: Sequence[int],
    *,
    repeats: int,
    settings: Settings,
) -> DimensionResult:
    plan = build_execution_plan(list(skills), get_skill=get_skill)
    # `plan.steps`, not the raw `skills` list: a dependency chain like `fel`
    # auto-adds `pca` (see `build_execution_plan`), and `execute_execution_plan`
    # needs a params entry for every step it actually runs, not just the
    # ones the caller named on the command line.
    plan_skills = [step.skill for step in plan.steps]
    backend_name = _resolved_backend_name(settings, plan_skills)
    params_by_skill = build_params_for_skills(plan_skills, {"demo": True})
    duration_samples = [
        _measure_cross_task_samples(
            plan,
            params_by_skill,
            workers=workers,
            repeats=repeats,
            settings=settings,
            backend_name=backend_name,
        )
        for workers in worker_values
    ]
    return build_dimension_result(
        label="cross_task",
        subject=",".join(skills),
        worker_values=worker_values,
        duration_samples=duration_samples,
    )


def _call_frame_parallel_backend_method(
    method_name: str,
    method: Any,
    *,
    topology: Path,
    trajectory: Path,
    frame_parallel: bool,
    n_workers: int | None,
) -> None:
    kwargs = {"frame_parallel": frame_parallel, "n_workers": n_workers}
    if method_name == "compute_hbonds":
        method(topology, trajectory, **kwargs)
    else:
        method(topology, trajectory, _DEMO_SELECTION, **kwargs)


def _measure_frame_parallel_samples(
    skill_name: str,
    *,
    workers: int,
    repeats: int,
    settings: Settings,
) -> list[float]:
    method_name = FRAME_PARALLEL_BACKEND_METHODS[skill_name]
    topology, trajectory = resolve_demo_trajectory_files()
    backend = resolve_run_backend(
        settings.default_backend,
        prefer_gmx=settings.prefer_gmx,
        required_capabilities=get_skill(skill_name).required_capabilities,
    ).backend
    method = getattr(backend, method_name)
    # workers == 1 is the serial baseline (mirrors `--no-frame-parallel`,
    # the CLI default); every higher value requests
    # MDAnalysis's own multiprocessing split-apply-combine at that worker
    # count via the `n_workers` keyword the `Backend` ABC already exposes.
    frame_parallel = workers > 1
    n_workers = workers if frame_parallel else None
    samples: list[float] = []
    for _ in range(repeats):
        start = time.perf_counter()
        _call_frame_parallel_backend_method(
            method_name,
            method,
            topology=topology,
            trajectory=trajectory,
            frame_parallel=frame_parallel,
            n_workers=n_workers,
        )
        samples.append(time.perf_counter() - start)
    return samples


def run_frame_parallel_dimension(
    skill_name: str,
    worker_values: Sequence[int],
    *,
    repeats: int,
    settings: Settings,
) -> DimensionResult:
    duration_samples = [
        _measure_frame_parallel_samples(
            skill_name, workers=workers, repeats=repeats, settings=settings
        )
        for workers in worker_values
    ]
    return build_dimension_result(
        label="frame_parallel",
        subject=skill_name,
        worker_values=worker_values,
        duration_samples=duration_samples,
    )


@dataclass(frozen=True)
class BenchmarkReport:
    environment: EnvironmentInfo
    worker_values: tuple[int, ...]
    repeats: int
    statistic: str
    cross_task: DimensionResult
    frame_parallel: DimensionResult | None
    created_at: str


def run_benchmark(
    *,
    skills: Sequence[str],
    worker_values: Sequence[int],
    repeats: int = DEFAULT_REPEATS,
    settings: Settings | None = None,
) -> BenchmarkReport:
    settings = settings or load_settings()
    environment = collect_environment_info()
    cross_task = run_cross_task_dimension(skills, worker_values, repeats=repeats, settings=settings)
    frame_parallel_skill = select_frame_parallel_skill(skills)
    frame_parallel = (
        run_frame_parallel_dimension(
            frame_parallel_skill,
            worker_values,
            repeats=repeats,
            settings=settings,
        )
        if frame_parallel_skill is not None
        else None
    )
    return BenchmarkReport(
        environment=environment,
        worker_values=tuple(worker_values),
        repeats=repeats,
        statistic=STATISTIC_NAME,
        cross_task=cross_task,
        frame_parallel=frame_parallel,
        created_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    )


def default_benchmark_output_dir(base: Path | None = None) -> Path:
    """`benchmarks/<timestamp>/`, deliberately outside `runs/`.

    A benchmark run is a one-off performance measurement, not an analysis
    run: it has no `manifest.json`/`plan.json`/`trace.json`/`report.md`
    (see `core/run_directory.py`), consumes no user trajectory, and its
    "steps" are repeated timing samples rather than a DAG. Reusing the run
    directory schema for it would either force it to fake fields that make
    no sense here (`input_files`, a `plan.json` DAG) or silently grow that
    schema to cover a case it was never designed for.
    """
    root = base or Path("benchmarks")
    return root / time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())


__all__ = [
    "DEFAULT_CROSS_TASK_SKILLS",
    "DEFAULT_REPEATS",
    "DEFAULT_WORKER_VALUES",
    "BenchmarkPoint",
    "BenchmarkReport",
    "DimensionResult",
    "EnvironmentInfo",
    "FRAME_PARALLEL_BACKEND_METHODS",
    "build_dimension_result",
    "collect_environment_info",
    "default_benchmark_output_dir",
    "run_benchmark",
    "run_cross_task_dimension",
    "run_frame_parallel_dimension",
    "select_frame_parallel_skill",
]
