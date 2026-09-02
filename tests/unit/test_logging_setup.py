"""configure_logging() seam: file gets JSON lines, terminal gets coloured text.

Only `_logger.error(...)` in `_fail` used to run in the whole codebase, and
the console handler excludes ERROR (so the two presentations of a failure
never double up) -- meaning the coloured terminal formatter never actually
ran. `cli/run.py` now also logs at INFO around a skill run, so this test
asserts the coloured path is real, not dead code.
"""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from gmx_agent.config.settings import Settings
from gmx_agent.core.logging_setup import _LOGGER_NAME, configure_logging, set_trace_id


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
