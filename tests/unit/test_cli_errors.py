"""CLI error reporting seam: classified message plus retry hint on stderr."""

from __future__ import annotations

import pytest
import typer

from gmx_agent.cli.errors import report_and_exit
from gmx_agent.core.errors import BackendError, UserInputError


def test_report_and_exit_stderr_text_includes_retry_hint_for_backend_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    printed: list[str] = []

    def fake_echo(message: str, err: bool = False) -> None:
        if err:
            printed.append(message)

    monkeypatch.setattr("gmx_agent.cli.errors.typer.echo", fake_echo)
    monkeypatch.setattr("gmx_agent.cli.errors.sys.stderr.isatty", lambda: False)

    with pytest.raises(typer.Exit) as exited:
        report_and_exit(BackendError("gmx rms failed"), trace_id="abc123", verbose=False)

    assert exited.value.exit_code == 1
    text = "\n".join(printed)
    assert "gmx rms failed" in text
    assert "abc123" in text
    assert "retry" in text.lower()


def test_report_and_exit_omits_retry_hint_for_user_input_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    printed: list[str] = []

    def fake_echo(message: str, err: bool = False) -> None:
        if err:
            printed.append(message)

    monkeypatch.setattr("gmx_agent.cli.errors.typer.echo", fake_echo)
    monkeypatch.setattr("gmx_agent.cli.errors.sys.stderr.isatty", lambda: False)

    with pytest.raises(typer.Exit):
        report_and_exit(UserInputError("bad path"), trace_id="abc123", verbose=False)

    text = "\n".join(printed)
    assert "bad path" in text
    assert "retry" not in text.lower()
