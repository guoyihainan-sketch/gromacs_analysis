"""configure_logging() seam: file gets JSON lines, terminal gets coloured text.

Only `_logger.error(...)` in `_fail` used to run in the whole codebase, and
the console handler excludes ERROR (so the two presentations of a failure
never double up) -- meaning the coloured terminal formatter never actually
ran. `cli/run.py` now also logs at INFO around a skill run, so this test
asserts the coloured path is real, not dead code.
"""

from __future__ import annotations

import logging
import multiprocessing
import os
import warnings
from logging.handlers import RotatingFileHandler
from pathlib import Path

import pytest

from gmx_agent.config.settings import Settings
from gmx_agent.core.logging_setup import _LOGGER_NAME, configure_logging, set_trace_id


def _rotating_file_target() -> Path:
    logger = logging.getLogger(_LOGGER_NAME)
    file_handlers = [h for h in logger.handlers if isinstance(h, RotatingFileHandler)]
    assert len(file_handlers) == 1
    return Path(file_handlers[0].baseFilename)


def test_info_record_reaches_the_coloured_console_handler(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = Settings(log_file=tmp_path / "gmx-agent.log")
    set_trace_id("test-trace-id")
    configure_logging(settings)

    logging.getLogger(_LOGGER_NAME).info("skill started")

    captured = capsys.readouterr()
    assert "skill started" in captured.err
    assert "test-trace-id" in captured.err
    assert "\033[" in captured.err  # ANSI colour code: the console formatter actually ran


def test_error_record_is_excluded_from_console_but_still_reaches_the_log_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    log_file = tmp_path / "gmx-agent.log"
    settings = Settings(log_file=log_file)
    set_trace_id("test-trace-id")
    configure_logging(settings)

    logging.getLogger(_LOGGER_NAME).error("boom")

    captured = capsys.readouterr()
    assert "boom" not in captured.err
    assert "boom" in log_file.read_text()


def test_file_handler_is_rotating_with_settings_driven_limits(tmp_path: Path) -> None:
    """The log file must never grow unbounded (P2-4): configure_logging()
    must install a RotatingFileHandler sized from Settings, not a bare
    FileHandler."""
    settings = Settings(
        log_file=tmp_path / "gmx-agent.log",
        log_file_max_bytes=12_345,
        log_file_backup_count=3,
    )
    configure_logging(settings)

    logger = logging.getLogger(_LOGGER_NAME)
    file_handlers = [h for h in logger.handlers if isinstance(h, RotatingFileHandler)]
    assert len(file_handlers) == 1
    assert file_handlers[0].maxBytes == 12_345
    assert file_handlers[0].backupCount == 3


def test_reconfigure_closes_previous_log_file_handle(tmp_path: Path) -> None:
    settings = Settings(log_file=tmp_path / "gmx-agent.log")
    configure_logging(settings)
    logging.getLogger(_LOGGER_NAME).info("open the delayed handler")
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", ResourceWarning)
        configure_logging(settings)
    leaked = [w for w in caught if issubclass(w.category, ResourceWarning)]
    assert leaked == []


def test_log_file_actually_rotates_once_max_bytes_is_exceeded(tmp_path: Path) -> None:
    log_file = tmp_path / "gmx-agent.log"
    settings = Settings(log_file=log_file, log_file_max_bytes=200, log_file_backup_count=2)
    configure_logging(settings)

    logger = logging.getLogger(_LOGGER_NAME)
    for _ in range(50):
        logger.info("a moderately long log line to fill up the rotation threshold quickly")

    assert log_file.with_name(log_file.name + ".1").exists()


def test_worker_processes_open_distinct_rotating_files_not_the_configured_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pool workers must not share the parent's RotatingFileHandler target.

    Spec: a worker (parent_process() is not None) writes stem.<pid>.suffix.
    Those paths are literals from that naming rule, not from production code.
    """
    log_file = tmp_path / "gmx-agent.log"
    settings = Settings(log_file=log_file)
    configure_logging(settings)
    parent_target = _rotating_file_target()
    assert parent_target == log_file.resolve()

    monkeypatch.setattr(multiprocessing, "parent_process", lambda: object())

    monkeypatch.setattr(os, "getpid", lambda: 11111)
    configure_logging(settings)
    worker_a = _rotating_file_target()

    monkeypatch.setattr(os, "getpid", lambda: 22222)
    configure_logging(settings)
    worker_b = _rotating_file_target()

    assert worker_a == (tmp_path / "gmx-agent.11111.log").resolve()
    assert worker_b == (tmp_path / "gmx-agent.22222.log").resolve()
    assert worker_a != parent_target
    assert worker_b != parent_target
    assert worker_a != worker_b
