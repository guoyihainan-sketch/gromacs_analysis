"""``gmxa doctor``: preflight environment and optional data-dir checks."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from gmx_agent.cli.errors import report_and_exit
from gmx_agent.cli.state import AppState
from gmx_agent.config.settings import Settings
from gmx_agent.core.doctor import CheckStatus, DoctorCheck, run_doctor
from gmx_agent.llm.availability import is_llm_available
from gmx_agent.llm.probe import probe_ollama_available


def _ollama_check(settings: Settings) -> DoctorCheck:
    if not probe_ollama_available(settings):
        return DoctorCheck(
            name="ollama",
            status=CheckStatus.WARN,
            detail=(
                f"cannot reach Ollama at {settings.llm_base_url}; "
                "deterministic `gmxa run` still works. Optional: bash scripts/setup_ollama.sh"
            ),
        )
    if not is_llm_available(settings):
        return DoctorCheck(
            name="ollama",
            status=CheckStatus.WARN,
            detail=(
                f"Ollama is up but model {settings.llm_model!r} is missing; "
                "pull it or set GMXA_LLM_MODEL"
            ),
        )
    return DoctorCheck(
        name="ollama",
        status=CheckStatus.OK,
        detail=f"{settings.llm_base_url} model={settings.llm_model}",
    )


def doctor_command(
    ctx: typer.Context,
    data_dir: Annotated[
        Path | None,
        typer.Option(
            "--data-dir",
            help=(
                "Optional MD output directory to inventory for topology/trajectory/index "
                "files before planning or running analyses."
            ),
        ),
    ] = None,
    strict: Annotated[
        bool,
        typer.Option(
            "--strict",
            help="Treat warnings (missing GROMACS/Ollama, incomplete data dir) as failures.",
        ),
    ] = False,
) -> None:
    """Check package, uv, GROMACS, Ollama, run-root writability, and optional data-dir."""
    state: AppState = ctx.obj
    try:
        report = run_doctor(
            state.settings,
            data_dir=data_dir,
            strict=strict,
            ollama_check=_ollama_check,
        )
    except typer.Exit:
        raise
    except Exception as exc:
        report_and_exit(exc, trace_id=state.trace_id, verbose=state.verbose)

    typer.echo(report.format_text())
    if report.failed:
        raise typer.Exit(code=2)
