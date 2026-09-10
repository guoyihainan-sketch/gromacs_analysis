"""Structured logging: JSON lines to a file, coloured human-readable to the terminal.

Every record carries a `trace_id`, generated once per process. The trace id
lives in a `contextvars.ContextVar` rather than being threaded through every
function call. contextvars do NOT cross process boundaries on their own; a
`ProcessPoolExecutor` worker must call
`set_trace_id()` again inside each worker process with the value passed down
from the parent.
"""

from __future__ import annotations

import contextvars
import json
import logging
import multiprocessing
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from gmx_agent.config.settings import Settings

_trace_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("trace_id", default="-")

_LOGGER_NAME = "gmx_agent"

_LEVEL_COLORS = {
    logging.DEBUG: "\033[36m",
    logging.INFO: "\033[32m",
    logging.WARNING: "\033[33m",
    logging.ERROR: "\033[31m",
    logging.CRITICAL: "\033[35m",
}
_RESET = "\033[0m"


def set_trace_id(trace_id: str) -> None:
    _trace_id_var.set(trace_id)


def get_trace_id() -> str:
    return _trace_id_var.get()


class _TraceIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.trace_id = get_trace_id()
        return True


class _MaxLevelFilter(logging.Filter):
    """Excludes records at or above `max_level`.

    The CLI prints its own one-line prose + trace id for real errors (see
    cli/main.py); the console handler stays below ERROR so that message is
    never printed twice in two different formats.
    """

    def __init__(self, max_level: int) -> None:
        super().__init__()
        self._max_level = max_level

    def filter(self, record: logging.LogRecord) -> bool:
        return record.levelno < self._max_level


class _JsonLinesFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "timestamp": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "trace_id": getattr(record, "trace_id", "-"),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload)


class _ColorConsoleFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        color = _LEVEL_COLORS.get(record.levelno, "")
        trace_id = getattr(record, "trace_id", "-")
        return f"{color}[{record.levelname}]{_RESET} {record.getMessage()} (trace_id={trace_id})"


def _process_log_file(log_file: Path) -> Path:
    if multiprocessing.parent_process() is None:
        return log_file
    return log_file.with_name(f"{log_file.stem}.{os.getpid()}{log_file.suffix}")


def configure_logging(settings: Settings) -> None:
    """Reset and reconfigure the `gmx_agent` logger tree from `settings`."""
    logger = logging.getLogger(_LOGGER_NAME)
    logger.setLevel(settings.log_level.value)
    # clear() drops refs without closing; RotatingFileHandler then leaks the log fd
    for handler in logger.handlers:
        handler.close()
    logger.handlers.clear()
    logger.propagate = False

    trace_filter = _TraceIdFilter()

    log_file = _process_log_file(settings.log_file)
    log_file.parent.mkdir(parents=True, exist_ok=True)
    # Workers inherit the same Settings.log_file and each emit on every step.
    # Sharing one RotatingFileHandler target interleaves and drops lines on
    # every concurrent write/rotation, so workers use stem.<pid>.suffix.
    file_handler = RotatingFileHandler(
        log_file,
        maxBytes=settings.log_file_max_bytes,
        backupCount=settings.log_file_backup_count,
        encoding="utf-8",
        delay=True,
    )
    file_handler.setFormatter(_JsonLinesFormatter())
    file_handler.addFilter(trace_filter)
    logger.addHandler(file_handler)

    console_handler = logging.StreamHandler(sys.stderr)
    console_handler.setFormatter(_ColorConsoleFormatter())
    console_handler.addFilter(trace_filter)
    console_handler.addFilter(_MaxLevelFilter(logging.ERROR))
    logger.addHandler(console_handler)
