"""CLI error reporting seam: classified message plus retry hint on stderr."""

from __future__ import annotations

import pytest
import typer

from gmx_agent.cli.errors import report_and_exit
from gmx_agent.core.errors import BackendError, InternalError, LLMError, UserInputError

# Spec table for report_and_exit — literals, not imported from production.
_USER_INPUT_EXIT = 2
_BACKEND_EXIT = 3
_LLM_EXIT = 4
_INTERNAL_EXIT = 5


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

    assert exited.value.exit_code == _BACKEND_EXIT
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


@pytest.mark.parametrize(
    ("exc", "expected_code"),
    (
        (UserInputError("bad path"), _USER_INPUT_EXIT),
        (BackendError("gmx rms failed"), _BACKEND_EXIT),
        (LLMError("ollama timed out"), _LLM_EXIT),
        (InternalError("cycle in plan"), _INTERNAL_EXIT),
    ),
)
def test_report_and_exit_uses_distinct_codes_per_error_class(
    monkeypatch: pytest.MonkeyPatch,
    exc: Exception,
    expected_code: int,
) -> None:
    monkeypatch.setattr("gmx_agent.cli.errors.sys.stderr.isatty", lambda: False)

    with pytest.raises(typer.Exit) as exited:
        report_and_exit(exc, trace_id="abc123", verbose=False)

    assert exited.value.exit_code == expected_code
