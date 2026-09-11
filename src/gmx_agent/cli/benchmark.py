"""`gmxa benchmark`: measure and report gmx-agent's parallel speedup.

Kept out of `cli/main.py` for the same reason `cli/run.py`/`cli/plan.py` are
their own modules: `main.py` stays a thin registry of Typer commands, and
this command's own option parsing/error handling lives next to the pipeline
it drives (`core.benchmark`).
"""

from __future__ import annotations

import logging
from pathlib import Path

import typer

from gmx_agent.cli.benchmark_render import write_benchmark_outputs
from gmx_agent.cli.errors import report_and_exit
from gmx_agent.cli.state import AppState
from gmx_agent.core.benchmark import (
    DEFAULT_CROSS_TASK_SKILLS,
    DEFAULT_REPEATS,
    DEFAULT_WORKER_VALUES,
    default_benchmark_output_dir,
    run_benchmark,
)
from gmx_agent.core.errors import UserInputError
from gmx_agent.skills.registry import all_skills

_logger = logging.getLogger("gmx_agent.cli.benchmark")

_DEFAULT_SKILLS_CSV = ",".join(DEFAULT_CROSS_TASK_SKILLS)
_DEFAULT_WORKERS_CSV = ",".join(str(value) for value in DEFAULT_WORKER_VALUES)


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


def benchmark_command(
    ctx: typer.Context,
    skills: str = typer.Option(
        _DEFAULT_SKILLS_CSV,
        "--skills",
        help=(
            "Comma-separated skill names to benchmark, e.g. 'rmsd,rmsf'. Run "
            "together (cross-task axis) via the same multi-skill process-pool "
            "mechanism as `gmxa run`; the first listed skill that supports "
            "frame-level parallelism is also benchmarked on that axis. "
            f"Default: '{_DEFAULT_SKILLS_CSV}'."
        ),
    ),
    workers: str = typer.Option(
        _DEFAULT_WORKERS_CSV,
        "--workers",
        help=(
            "Comma-separated parallelism degrees to measure, e.g. '1,2,4'. "
            "Must include 1; every speedup is reported relative to that "
            "1-worker serial baseline, not the first listed value. "
            f"Default: '{_DEFAULT_WORKERS_CSV}'."
        ),
    ),
    repeats: int = typer.Option(
        DEFAULT_REPEATS,
        "--repeats",
        min=1,
        help=(
            "Timing repeats per (skill-set, worker-count) data point; the "
            f"median is reported. Default: {DEFAULT_REPEATS}."
        ),
    ),
    output_dir: Path | None = typer.Option(  # noqa: B008 -- typer's own documented CLI-option idiom
        None,
        "--output-dir",
        help=(
            "Directory to write results.json/results.csv/speedup.png/report.md "
            "into. Default: 'benchmarks/<UTC timestamp>/', deliberately "
            "separate from `gmxa run`'s run directories (see "
            "`core.benchmark.default_benchmark_output_dir`)."
        ),
    ),
    verbose: bool = typer.Option(
        False,
        "--verbose",
        help="On error, print the full traceback instead of a one-line summary.",
    ),
) -> None:
    """Measure real wall-clock speedup across the cross-task and frame-level parallel axes."""
    state: AppState = ctx.obj
    effective_verbose = state.verbose or verbose
    try:
        skill_names = parse_skill_list(skills)
        worker_values = parse_int_list(workers, flag="--workers")
        report = run_benchmark(
            skills=skill_names,
            worker_values=worker_values,
            repeats=repeats,
            settings=state.settings,
        )
        target_dir = output_dir if output_dir is not None else default_benchmark_output_dir()
        artifacts = write_benchmark_outputs(report, target_dir)
    except typer.Exit:
        raise
    except Exception as exc:
        report_and_exit(exc, trace_id=state.trace_id, verbose=effective_verbose, logger=_logger)
        return

    typer.echo(f"benchmark data (json): {artifacts.results_json}")
    typer.echo(f"benchmark data (csv): {artifacts.results_csv}")
    typer.echo(f"speedup plot: {artifacts.speedup_png}")
    typer.echo(f"report: {artifacts.report_md}")
