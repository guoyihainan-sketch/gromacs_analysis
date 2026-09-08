"""Speedup benchmark for gmx-agent's two parallel execution axes (ticket 27).

This module measures wall-clock time; it does not implement or modify any
parallelism itself. It calls exactly two existing entry points, both already
shipped by earlier tickets:

* Cross-task parallelism (ticket 08): `core.orchestrator.execute_execution_plan`,
  which fans multiple independent skills out across a `ProcessPoolExecutor`
  sized by its `max_workers` argument.
* Frame-level parallelism (ticket 16): `Backend.compute_rmsd`/`compute_hbonds`/
  `compute_gyrate`'s own `frame_parallel`/`n_workers` keyword arguments. This
  benchmark calls the `Backend` directly rather than through a `Skill.run()`
  (which today always passes `n_workers=None`, i.e. "let MDAnalysis pick"),
  because `n_workers` is the only lever this axis exposes for a caller who
  wants a controlled degree of parallelism -- the `Backend` ABC already
  supports it; no skill or orchestrator code changes to expose it here.

Every measurement below runs against the bundled MDAnalysis AdK test
trajectory (the same PSF/DCD every skill's own `--demo` flag resolves to),
so `gmxa benchmark` works with no GROMACS, no user-supplied data, and no
network access -- the same guarantee the rest of the CLI already makes.
"""

from __future__ import annotations

import csv
import io
import json
import os
import statistics
import tempfile
import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
from matplotlib.figure import Figure

from gmx_agent.backends.registry import resolve_backend
from gmx_agent.cli.run import build_params_for_skills
from gmx_agent.config.settings import Settings, load_settings
from gmx_agent.core.dag import build_execution_plan
from gmx_agent.core.errors import InternalError, UserInputError
from gmx_agent.core.logging_setup import set_trace_id
from gmx_agent.core.orchestrator import execute_execution_plan
from gmx_agent.skills.registry import all_skills, get_skill

DEFAULT_CROSS_TASK_SKILLS: tuple[str, ...] = ("rmsd", "rmsf", "gyrate", "hbond")
DEFAULT_WORKER_VALUES: tuple[int, ...] = (1, 2, 4)
DEFAULT_REPEATS = 3
STATISTIC_NAME = "median"

# Skills whose backend method exposes the `frame_parallel`/`n_workers`
# keywords this benchmark drives directly (see module docstring). Kept as
# its own mapping rather than reusing the frame-parallel support matrix
# guard test 1:1: that matrix lives in test code (ticket 16), and a skill
# could in principle support frame parallelism through a backend method
# this benchmark does not yet know how to call generically (differing
# positional signatures below already need a per-skill branch).
FRAME_PARALLEL_BACKEND_METHODS: dict[str, str] = {
    "rmsd": "compute_rmsd",
    "hbond": "compute_hbonds",
    "gyrate": "compute_gyrate",
}

_DEMO_SELECTION = "protein and name CA"


def parse_int_list(raw: str, *, flag: str) -> list[int]:
    """Parse a `--workers`-style comma-separated list of positive integers."""
    values: list[int] = []
    for chunk in raw.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        try:
            value = int(chunk)
        except ValueError as exc:
            raise UserInputError(f"{flag} expects comma-separated integers, got {raw!r}") from exc
        if value < 1:
            raise UserInputError(f"{flag} values must be >= 1, got {value}")
        values.append(value)
    if not values:
        raise UserInputError(f"{flag} requires at least one value")
    return values


def parse_skill_list(raw: str, *, flag: str = "--skills") -> list[str]:
    """Parse a `--skills`-style comma-separated list, validated against the registry."""
    names = [chunk.strip() for chunk in raw.split(",") if chunk.strip()]
    if not names:
        raise UserInputError(f"{flag} requires at least one skill name")
    known = all_skills()
    unknown = [name for name in names if name not in known]
    if unknown:
        raise UserInputError(
            f"{flag} named unknown skill(s): {', '.join(unknown)}; "
            f"known skills: {', '.join(sorted(known))}"
        )
    return names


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
    baseline = medians[0]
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


def _fresh_trace_id() -> str:
    return uuid.uuid4().hex[:12]


def _measure_cross_task_samples(
    skills: Sequence[str],
    *,
    workers: int,
    repeats: int,
    settings: Settings,
) -> list[float]:
    plan = build_execution_plan(list(skills), get_skill=get_skill)
    # `plan.steps`, not the raw `skills` list: a dependency chain like `fel`
    # auto-adds `pca` (see `build_execution_plan`), and `execute_execution_plan`
    # needs a params entry for every step it actually runs, not just the
    # ones the caller named on the command line.
    params_by_skill = build_params_for_skills([step.skill for step in plan.steps], {"demo": True})
    samples: list[float] = []
    for _ in range(repeats):
        trace_id = _fresh_trace_id()
        set_trace_id(trace_id)
        with tempfile.TemporaryDirectory(prefix="gmxa-benchmark-cross-task-") as tmp_dir:
            start = time.perf_counter()
            execute_execution_plan(
                plan,
                params_by_skill=params_by_skill,
                trace_id=trace_id,
                run_dir=Path(tmp_dir),
                backend_name=settings.default_backend,
                settings=settings,
                strict_hash=False,
                max_workers=workers,
                force_process_pool=True,
            )
            samples.append(time.perf_counter() - start)
    return samples


def run_cross_task_dimension(
    skills: Sequence[str],
    worker_values: Sequence[int],
    *,
    repeats: int,
    settings: Settings,
) -> DimensionResult:
    duration_samples = [
        _measure_cross_task_samples(skills, workers=workers, repeats=repeats, settings=settings)
        for workers in worker_values
    ]
    return build_dimension_result(
        label="cross_task",
        subject=",".join(skills),
        worker_values=worker_values,
        duration_samples=duration_samples,
    )


def _resolve_demo_topology_trajectory() -> tuple[Path, Path]:
    from MDAnalysis.tests.datafiles import DCD, PSF

    return Path(PSF), Path(DCD)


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
    backend_name: str,
) -> list[float]:
    method_name = FRAME_PARALLEL_BACKEND_METHODS[skill_name]
    topology, trajectory = _resolve_demo_topology_trajectory()
    backend = resolve_backend(backend_name)
    method = getattr(backend, method_name)
    # workers == 1 is the serial baseline (mirrors `--no-frame-parallel`,
    # the CLI default from ticket 16); every higher value requests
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
    backend_name: str,
) -> DimensionResult:
    duration_samples = [
        _measure_frame_parallel_samples(
            skill_name, workers=workers, repeats=repeats, backend_name=backend_name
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
            backend_name=settings.default_backend,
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


@dataclass(frozen=True)
class BenchmarkArtifacts:
    output_dir: Path
    results_json: Path
    results_csv: Path
    speedup_png: Path
    report_md: Path


def _dimension_to_json(result: DimensionResult) -> dict[str, Any]:
    return {
        "subject": result.subject,
        "points": [
            {
                "workers": point.workers,
                "duration_s": point.duration_s,
                "speedup": point.speedup,
                "samples_s": list(point.samples_s),
            }
            for point in result.points
        ],
    }


def _report_to_json(report: BenchmarkReport) -> dict[str, Any]:
    return {
        "created_at": report.created_at,
        "statistic": report.statistic,
        "repeats": report.repeats,
        "worker_values": list(report.worker_values),
        "environment": report.environment.as_dict(),
        "dimensions": {
            "cross_task": _dimension_to_json(report.cross_task),
            "frame_parallel": (
                _dimension_to_json(report.frame_parallel)
                if report.frame_parallel is not None
                else None
            ),
        },
    }


_CSV_HEADER = ["dimension", "subject", "workers", "duration_s", "speedup"]


def _dimension_to_csv_rows(result: DimensionResult) -> list[list[Any]]:
    return [
        [result.label, result.subject, point.workers, point.duration_s, point.speedup]
        for point in result.points
    ]


def _write_results_csv(report: BenchmarkReport, path: Path) -> None:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(_CSV_HEADER)
    writer.writerows(_dimension_to_csv_rows(report.cross_task))
    if report.frame_parallel is not None:
        writer.writerows(_dimension_to_csv_rows(report.frame_parallel))
    path.write_text(buffer.getvalue(), encoding="utf-8")


def _plot_speedup(report: BenchmarkReport) -> Figure:
    figure, axis = plt.subplots(figsize=(6, 5))
    ideal = list(report.worker_values)
    axis.plot(ideal, ideal, linestyle="--", color="gray", label="ideal linear (y=x)")
    axis.plot(
        [point.workers for point in report.cross_task.points],
        [point.speedup for point in report.cross_task.points],
        marker="o",
        color="steelblue",
        label=f"cross-task ({report.cross_task.subject})",
    )
    if report.frame_parallel is not None:
        axis.plot(
            [point.workers for point in report.frame_parallel.points],
            [point.speedup for point in report.frame_parallel.points],
            marker="s",
            color="coral",
            label=f"frame-parallel ({report.frame_parallel.subject})",
        )
    axis.set_xlabel("workers")
    axis.set_ylabel(f"speedup (relative to workers={ideal[0]})")
    axis.set_title("gmx-agent parallel speedup")
    axis.legend()
    figure.tight_layout()
    return figure


def _dimension_to_markdown_table(result: DimensionResult) -> str:
    lines = ["| workers | duration_s | speedup |", "|---|---|---|"]
    for point in result.points:
        lines.append(f"| {point.workers} | {point.duration_s:.4f} | {point.speedup:.3f} |")
    return "\n".join(lines)


def _or_unknown(value: int | None) -> str:
    return str(value) if value is not None else "unknown"


def _write_report_md(report: BenchmarkReport, path: Path, *, speedup_png_name: str) -> None:
    env = report.environment
    lines = [
        "# gmx-agent parallel speedup benchmark",
        "",
        f"Generated: {report.created_at} · statistic: {report.statistic} of "
        f"{report.repeats} repeats per data point.",
        "",
        "## Environment",
        "",
        f"- CPU cores (`os.cpu_count()`): {_or_unknown(env.cpu_count)}",
        f"- Memory: {_or_unknown(env.memory_bytes)} bytes",
        f"- Demo trajectory frames: {_or_unknown(env.n_frames)}",
        f"- Demo trajectory atoms: {_or_unknown(env.n_atoms)}",
        "",
        f"## Cross-task parallelism ({report.cross_task.subject})",
        "",
        _dimension_to_markdown_table(report.cross_task),
        "",
    ]
    if report.frame_parallel is not None:
        lines += [
            f"## Frame-level parallelism ({report.frame_parallel.subject})",
            "",
            _dimension_to_markdown_table(report.frame_parallel),
            "",
        ]
    lines += [f"![speedup curve]({speedup_png_name})", ""]
    path.write_text("\n".join(lines), encoding="utf-8")


def write_benchmark_outputs(report: BenchmarkReport, output_dir: Path) -> BenchmarkArtifacts:
    output_dir.mkdir(parents=True, exist_ok=True)

    results_json = output_dir / "results.json"
    results_json.write_text(json.dumps(_report_to_json(report), indent=2), encoding="utf-8")

    results_csv = output_dir / "results.csv"
    _write_results_csv(report, results_csv)

    speedup_png = output_dir / "speedup.png"
    figure = _plot_speedup(report)
    figure.savefig(speedup_png, dpi=150, bbox_inches="tight")
    plt.close(figure)

    report_md = output_dir / "report.md"
    _write_report_md(report, report_md, speedup_png_name=speedup_png.name)

    return BenchmarkArtifacts(
        output_dir=output_dir,
        results_json=results_json,
        results_csv=results_csv,
        speedup_png=speedup_png,
        report_md=report_md,
    )


__all__ = [
    "DEFAULT_CROSS_TASK_SKILLS",
    "DEFAULT_REPEATS",
    "DEFAULT_WORKER_VALUES",
    "BenchmarkArtifacts",
    "BenchmarkPoint",
    "BenchmarkReport",
    "DimensionResult",
    "EnvironmentInfo",
    "FRAME_PARALLEL_BACKEND_METHODS",
    "build_dimension_result",
    "collect_environment_info",
    "default_benchmark_output_dir",
    "parse_int_list",
    "parse_skill_list",
    "run_benchmark",
    "run_cross_task_dimension",
    "run_frame_parallel_dimension",
    "select_frame_parallel_skill",
    "write_benchmark_outputs",
]
