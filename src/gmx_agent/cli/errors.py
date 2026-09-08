"""Shared "report one line of prose plus a trace id, never a traceback" behaviour.

Two call sites need this: the root callback in `cli/main.py` (where a failure
can happen before logging is configured, or be `configure_logging` itself
failing) and the per-skill command in `cli/run.py` (where logging is already
up). Both must produce identical user-facing output, so the formatting lives
here once instead of twice.
"""

from __future__ import annotations

import io
import logging
import sys
import traceback

import typer
from rich.console import Console

from gmx_agent.core.errors import RetryPolicy, classify

_RETRIABLE_HINT = "This error may be transient; retry the same command."


def report_and_exit(
    exc: BaseException,
    *,
    trace_id: str,
    verbose: bool,
    logger: logging.Logger | None = None,
) -> None:
    """Classify `exc`, print the one-line user-facing message, then exit(1).

    `logger` is optional and must be omitted whenever logging may not be
    configured yet (or may be exactly what failed) -- this function never
    depends on it to produce correct user-facing output.
    """
    if isinstance(exc, typer.Exit):
        raise
    error = classify(exc)
    if logger is not None:
        logger.error("%s", error, exc_info=exc)
    hint = f" {_RETRIABLE_HINT}" if error.retry_policy is RetryPolicy.RETRIABLE else ""
    if sys.stderr.isatty() and not isinstance(sys.stderr, io.StringIO):
        console = Console(stderr=True)
        console.print(f"[red]{error}[/red] (trace_id: {trace_id}){hint}", soft_wrap=False)
    else:
        typer.echo(f"{error} (trace_id: {trace_id}){hint}", err=True)
    if verbose:
        typer.echo("", err=True)
        traceback.print_exc()
    raise typer.Exit(code=1)
