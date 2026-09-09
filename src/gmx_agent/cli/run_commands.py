"""Typer command construction for `gmxa run` skill subcommands."""

from __future__ import annotations

import inspect
import os
from pathlib import Path
from typing import Any

import typer

from gmx_agent.cli.params import build_params_option, build_params_signature
from gmx_agent.cli.run_execute import run_from_targets
from gmx_agent.cli.run_output import RunOutputFormat
from gmx_agent.core.skill import Skill
from gmx_agent.skills.registry import all_skills


def _common_run_parameters() -> list[inspect.Parameter]:
    return [
        inspect.Parameter("ctx", inspect.Parameter.POSITIONAL_OR_KEYWORD, annotation=typer.Context),
        inspect.Parameter(
            "verbose",
            inspect.Parameter.KEYWORD_ONLY,
            default=typer.Option(
                False,
                "--verbose",
                help="On error, print the full traceback instead of a one-line summary.",
            ),
            annotation=bool,
        ),
        inspect.Parameter(
            "resume",
            inspect.Parameter.KEYWORD_ONLY,
            default=typer.Option(
                None,
                "--resume",
                help=(
                    "Continue in an existing run directory, skipping steps whose "
                    "fingerprint is unchanged. Does not create a second directory."
                ),
            ),
            annotation=Path | None,
        ),
        inspect.Parameter(
            "strict_hash",
            inspect.Parameter.KEYWORD_ONLY,
            default=typer.Option(
                False,
                "--strict-hash",
                help=(
                    "Identify input files by content hash instead of path, size, and "
                    "mtime. Large trajectories: hashing reads the whole file."
                ),
            ),
            annotation=bool,
        ),
        inspect.Parameter(
            "workers",
            inspect.Parameter.KEYWORD_ONLY,
            default=typer.Option(
                None,
                "--workers",
                min=1,
                help=(
                    "L1 process-pool size for multi-skill runs, and L2 "
                    "`n_workers` forwarded to `Backend.compute_*`. "
                    f"Default: min(CPU cores, step count) ({os.cpu_count() or 1} cores detected)."
                ),
            ),
            annotation=int | None,
        ),
        inspect.Parameter(
            "step_timeout",
            inspect.Parameter.KEYWORD_ONLY,
            default=typer.Option(
                None,
                "--step-timeout",
                min=0.001,
                help=(
                    "Maximum seconds each skill step may run before termination. "
                    "Default: unlimited. Applies per step, not per run."
                ),
            ),
            annotation=float | None,
        ),
        inspect.Parameter(
            "frame_parallel",
            inspect.Parameter.KEYWORD_ONLY,
            default=typer.Option(
                False,
                "--frame-parallel/--no-frame-parallel",
                help=(
                    "Split trajectory frames across worker processes within each "
                    "analysis that supports frame-level parallelism. Off by default "
                    "because large frames combined with high worker counts can "
                    "exhaust memory."
                ),
            ),
            annotation=bool,
        ),
        inspect.Parameter(
            "backend",
            inspect.Parameter.KEYWORD_ONLY,
            default=typer.Option(
                None,
                "--backend",
                help=(
                    "Compute backend: mdanalysis (default path), gmx (native GROMACS "
                    "when installed), or auto (respect prefer_gmx in config)."
                ),
            ),
            annotation=str | None,
        ),
        inspect.Parameter(
            "output",
            inspect.Parameter.KEYWORD_ONLY,
            default=typer.Option(
                RunOutputFormat.text,
                "--output",
                help="Output format: text (default, human-readable) or json (machine-readable).",
            ),
            annotation=RunOutputFormat,
        ),
    ]


def _build_run_command(skill_cls: type[Skill[Any]]) -> Any:
    params_model = skill_cls.Params
    params_signature = build_params_signature(params_model)

    def _command(
        ctx: typer.Context,
        verbose: bool = False,
        resume: Path | None = None,
        strict_hash: bool = False,
        workers: int | None = None,
        step_timeout: float | None = None,
        frame_parallel: bool = False,
        backend: str | None = None,
        output: RunOutputFormat = RunOutputFormat.text,
        **kwargs: Any,
    ) -> None:
        run_from_targets(
            ctx,
            [skill_cls.name],
            verbose=verbose,
            resume=resume,
            strict_hash=strict_hash,
            workers=workers,
            step_timeout=step_timeout,
            frame_parallel=frame_parallel,
            backend_choice=backend,
            use_process_pool=False,
            output_format=output.value,
            **kwargs,
        )

    _command.__signature__ = inspect.Signature(  # type: ignore[attr-defined]
        [*_common_run_parameters(), *params_signature.parameters.values()]
    )
    _command.__doc__ = skill_cls.description
    _command.__name__ = f"run_{skill_cls.name}"
    return _command


def _merged_params_signature() -> inspect.Signature:
    seen: dict[str, Any] = {}
    for skill_cls in all_skills().values():
        for field_name, field_info in skill_cls.Params.model_fields.items():
            if field_name not in seen:
                seen[field_name] = field_info

    return inspect.Signature(
        [build_params_option(field_name, field_info) for field_name, field_info in seen.items()]
    )


def _explicit_param_names(ctx: typer.Context, kwargs: dict[str, Any]) -> list[str]:
    explicit: list[str] = []
    for key in kwargs:
        source = ctx.get_parameter_source(key)
        source_name = getattr(source, "name", None)
        if source_name is not None and source_name not in {"DEFAULT", "DEFAULT_MAP"}:
            explicit.append(key)
    return explicit


def _build_multi_run_command() -> Any:
    params_signature = _merged_params_signature()

    def _multi_command(
        ctx: typer.Context,
        skills: list[str],
        verbose: bool = False,
        resume: Path | None = None,
        strict_hash: bool = False,
        workers: int | None = None,
        step_timeout: float | None = None,
        frame_parallel: bool = False,
        backend: str | None = None,
        output: RunOutputFormat = RunOutputFormat.text,
        **kwargs: Any,
    ) -> None:
        run_from_targets(
            ctx,
            skills,
            verbose=verbose,
            resume=resume,
            strict_hash=strict_hash,
            workers=workers,
            step_timeout=step_timeout,
            frame_parallel=frame_parallel,
            backend_choice=backend,
            use_process_pool=True,
            output_format=output.value,
            explicit_param_names=_explicit_param_names(ctx, kwargs),
            **kwargs,
        )

    skills_parameter = inspect.Parameter(
        "skills",
        inspect.Parameter.POSITIONAL_OR_KEYWORD,
        default=inspect.Parameter.empty,
        annotation=list[str],
    )
    _multi_command.__signature__ = inspect.Signature(  # type: ignore[attr-defined]
        [skills_parameter, *_common_run_parameters(), *params_signature.parameters.values()]
    )
    _multi_command.__doc__ = (
        "Run multiple analysis skills in parallel when they have no dependencies."
    )
    _multi_command.__name__ = "run_multi"
    return _multi_command


def register_skill_commands() -> None:
    """Wire every registered skill up as a `run_app` subcommand. Call once at CLI startup."""
    from gmx_agent.cli.run import run_app

    for skill_name, skill_cls in all_skills().items():
        run_app.command(name=skill_name)(_build_run_command(skill_cls))
    run_app.command(name="_multi", hidden=True)(_build_multi_run_command())
