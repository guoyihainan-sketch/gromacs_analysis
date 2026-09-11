"""Terminal/JSON rendering for `gmxa run`."""

from __future__ import annotations

import io
import json
import sys
from enum import StrEnum
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from gmx_agent.core.i18n import Locale, translate
from gmx_agent.core.orchestrator import StepExecution
from gmx_agent.core.report import IN_SKILL_BACKEND_LABEL
from gmx_agent.core.run_serialization import serialized_backend
from gmx_agent.core.skill import SkillResult, SkillStatus
from gmx_agent.core.tool_result import project_tool_result, project_tool_result_from_run_dir


class RunOutputFormat(StrEnum):
    text = "text"
    json = "json"


def _console() -> Console:
    return Console()


def _rich_terminal_output() -> bool:
    """True when stdout is an interactive terminal, not a pipe or test capture buffer."""
    return sys.stdout.isatty() and not isinstance(sys.stdout, io.StringIO)


def json_output_mode(output_format: str) -> bool:
    return output_format == "json"


def status_spinner_enabled(output_format: str) -> bool:
    if json_output_mode(output_format):
        return sys.stderr.isatty() and not isinstance(sys.stderr, io.StringIO)
    return _rich_terminal_output()


def status_console(output_format: str) -> Console:
    if json_output_mode(output_format):
        return Console(stderr=True)
    return _console()


def _emit_json_output(payload: dict[str, object]) -> None:
    typer.echo(json.dumps(payload, indent=2))


def emit_tool_result_json(
    *,
    target: str,
    executions: list[StepExecution],
    trace_id: str,
    run_dir: Path | None,
    configured_backend: str | None = None,
    max_bytes: int | None = None,
) -> None:
    _emit_json_output(
        project_tool_result(
            target=target,
            executions=executions,
            trace_id=trace_id,
            run_dir=run_dir,
            configured_backend=configured_backend,
            max_bytes=max_bytes,
        )
    )


def emit_tool_result_json_from_run_dir(
    run_dir: Path,
    *,
    target: str,
    max_bytes: int | None = None,
) -> None:
    _emit_json_output(project_tool_result_from_run_dir(run_dir, target=target, max_bytes=max_bytes))


def print_result(result: SkillResult, run_dir: Path, locale: Locale) -> None:
    cache_note = translate("run.cache_hit_suffix", locale) if result.cache_hit else ""
    recorded = serialized_backend(result.skill, result.backend_used)
    header = translate(
        "run.result_line",
        locale,
        skill=result.skill,
        backend=IN_SKILL_BACKEND_LABEL if recorded is None else recorded,
        backend_label=translate("run.backend_label", locale),
        duration_s=result.duration_s,
        cache_note=cache_note,
    )
    if _rich_terminal_output():
        console = _console()
        console.print(header)
        if result.metrics:
            table = Table(show_header=True, header_style="bold")
            table.add_column(translate("run.metrics_table_column_name", locale))
            table.add_column(translate("run.metrics_table_column_value", locale))
            for metric_name, metric in result.metrics.items():
                table.add_row(metric_name, metric.render())
            console.print(table)
        warning_prefix = translate("run.warning_prefix", locale)
        for warning in result.warnings:
            console.print(f"[yellow]{warning_prefix}[/yellow] {warning}")
        console.print(translate("run.run_directory", locale, run_dir=run_dir), soft_wrap=False)
    else:
        typer.echo(header)
        for metric_name, metric in result.metrics.items():
            typer.echo(f"  {metric_name}: {metric.render()}")
        warning_prefix = translate("run.warning_prefix", locale)
        for warning in result.warnings:
            typer.echo(f"{warning_prefix} {warning}", err=True)
        typer.echo(translate("run.run_directory", locale, run_dir=run_dir))


def announce_interrupted(run_dir: Path, locale: Locale) -> None:
    message = translate("run.interrupted", locale, run_dir=run_dir)
    if _rich_terminal_output():
        _console().print(f"[yellow]{message}[/yellow]")
    else:
        typer.echo(message, err=True)


def summarize_and_exit(
    executions: list[StepExecution],
    *,
    trace_id: str,
    verbose: bool,
    multi_skill: bool,
    locale: Locale,
    output_format: str = "text",
) -> None:
    failed_executions = [e for e in executions if e.error is not None]
    blocked = [e.skill for e in executions if e.blocked]

    if not json_output_mode(output_format) and multi_skill and (failed_executions or blocked):
        if failed_executions:
            message = translate(
                "run.failed_steps",
                locale,
                steps=", ".join(e.skill for e in failed_executions),
            )
            if _rich_terminal_output():
                _console().print(message)
            else:
                typer.echo(message, err=True)
        if blocked:
            message = translate("run.blocked_steps", locale, steps=", ".join(blocked))
            if _rich_terminal_output():
                _console().print(message)
            else:
                typer.echo(message, err=True)
        ok = [
            e.skill
            for e in executions
            if not e.blocked
            and e.error is None
            and e.result is not None
            and e.result.status in {SkillStatus.OK, SkillStatus.SKIPPED}
        ]
        if ok:
            message = translate("run.ok_steps", locale, steps=", ".join(ok))
            if _rich_terminal_output():
                _console().print(message)
            else:
                typer.echo(message)

    if failed_executions:
        if not json_output_mode(output_format):
            for execution in failed_executions:
                error_line = f"{execution.error} (trace_id: {trace_id})"
                if _rich_terminal_output():
                    _console().print(f"[red]{error_line}[/red]", soft_wrap=False)
                else:
                    typer.echo(error_line, err=True)
                if verbose and execution.error is not None:
                    typer.echo("", err=True)
                    if execution.error.__cause__ is not None:
                        import traceback

                        traceback.print_exception(
                            type(execution.error.__cause__),
                            execution.error.__cause__,
                            execution.error.__cause__.__traceback__,
                        )
        raise typer.Exit(code=1)


__all__ = [
    "RunOutputFormat",
    "announce_interrupted",
    "emit_tool_result_json",
    "emit_tool_result_json_from_run_dir",
    "json_output_mode",
    "print_result",
    "status_console",
    "status_spinner_enabled",
    "summarize_and_exit",
]
