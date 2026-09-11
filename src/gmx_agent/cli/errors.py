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
from typing import NoReturn

import typer
from rich.console import Console

from gmx_agent.core.errors import (
    BackendError,
    GmxAgentError,
    InternalError,
    LLMError,
    RetryPolicy,
    UserInputError,
    classify,
)

_RETRIABLE_HINT = "This error may be transient; retry the same command."

# Process exit codes for the four taxonomy classes. 130 is reserved for
# KeyboardInterrupt and is never assigned here.
_EXIT_CODE_BY_CLASS: dict[type[GmxAgentError], int] = {
    UserInputError: 2,
    BackendError: 3,
    LLMError: 4,
    InternalError: 5,
}


def _exit_code_for(error: GmxAgentError) -> int:
    for cls in type(error).__mro__:
        if cls in _EXIT_CODE_BY_CLASS:
            return _EXIT_CODE_BY_CLASS[cls]
    return _EXIT_CODE_BY_CLASS[InternalError]


def report_and_exit(
    exc: BaseException,
    *,
    trace_id: str,
    verbose: bool,
    logger: logging.Logger | None = None,
) -> NoReturn:
    """Classify `exc`, print the one-line user-facing message, then exit.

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
    raise typer.Exit(code=_exit_code_for(error))
