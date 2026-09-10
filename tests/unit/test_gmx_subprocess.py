"""GROMACS subprocess hardening (ticket 08)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from gmx_agent.backends.gmx_subprocess import (
    DEFAULT_GMX_CAPTURE_MAX_BYTES,
    run_gmx_command,
    truncate_captured_output,
)
from gmx_agent.core.errors import BackendError


def test_truncate_captured_output_preserves_head_and_tail() -> None:
    body = "E" * 100
    text = f"HEAD-{body}-TAIL"
    truncated = truncate_captured_output(text, max_bytes=40)
    assert truncated.startswith("HEAD-")
    assert truncated.endswith("-TAIL")
    assert "truncated" in truncated


def test_run_gmx_command_timeout_raises_backend_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake_gmx = tmp_path / "gmx"
    fake_gmx.write_text("#!/bin/sh\nsleep 10\n")
    fake_gmx.chmod(0o755)
    monkeypatch.setattr(
        "gmx_agent.backends.gmx_subprocess.gmx_executable",
        lambda: str(fake_gmx),
    )

    with pytest.raises(BackendError, match=r"timed out after 1s"):
        run_gmx_command(["--version"], timeout_s=1)


def test_run_gmx_command_replaces_invalid_utf8(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake_gmx = tmp_path / "gmx"
    fake_gmx.write_text(
        "#!/usr/bin/env python3\nimport sys\nsys.stderr.buffer.write(b'\\xff\\xfe\\xfd')\n"
    )
    fake_gmx.chmod(0o755)
    monkeypatch.setattr(
        "gmx_agent.backends.gmx_subprocess.gmx_executable",
        lambda: str(fake_gmx),
    )

    result = run_gmx_command(["--version"], timeout_s=5)
    assert result.returncode == 0
    assert "\ufffd" in result.stderr


def test_run_gmx_command_truncates_large_stderr(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake_gmx = tmp_path / "gmx"
    fake_gmx.write_text(
        "#!/bin/sh\n"
        "printf 'START_MARKER'\n"
        "printf '%*s' 50000 '' | tr ' ' 'M' >&2\n"
        "printf 'END_MARKER' >&2\n"
        "exit 1\n"
    )
    fake_gmx.chmod(0o755)
    monkeypatch.setattr(
        "gmx_agent.backends.gmx_subprocess.gmx_executable",
        lambda: str(fake_gmx),
    )

    result = run_gmx_command(
        ["--version"],
        timeout_s=5,
        capture_max_bytes=512,
    )
    assert result.returncode == 1
    assert "END_MARKER" in result.stderr
    assert "truncated" in result.stderr
    assert len(result.stderr.encode("utf-8")) < DEFAULT_GMX_CAPTURE_MAX_BYTES


def test_run_gmx_command_missing_executable_raises_backend_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("gmx_agent.backends.gmx_subprocess.gmx_executable", lambda: None)
    with pytest.raises(BackendError, match="not installed"):
        run_gmx_command(["rms"])


def test_run_gmx_command_oserror_raises_backend_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "gmx_agent.backends.gmx_subprocess.gmx_executable",
        lambda: "gmx",
    )

    def _boom(*args: object, **kwargs: object) -> None:
        raise OSError("exec failed")

    monkeypatch.setattr("gmx_agent.backends.gmx_subprocess.subprocess.run", _boom)
    with pytest.raises(BackendError, match="failed to launch"):
        run_gmx_command(["rms"])


def test_run_gmx_command_none_stdin_sends_eof_not_inherited_terminal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("gmx_agent.backends.gmx_subprocess.gmx_executable", lambda: "gmx")
    captured: dict[str, object] = {}

    def _fake_run(*_args: object, **kwargs: object) -> SimpleNamespace:
        captured["input"] = kwargs.get("input")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("gmx_agent.backends.gmx_subprocess.subprocess.run", _fake_run)
    run_gmx_command(["--version"])
    assert captured["input"] == ""


def test_run_gmx_command_sets_lc_numeric_c(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("gmx_agent.backends.gmx_subprocess.gmx_executable", lambda: "gmx")
    captured: dict[str, object] = {}

    def _fake_run(*_args: object, **kwargs: object) -> SimpleNamespace:
        captured["env"] = kwargs.get("env")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("gmx_agent.backends.gmx_subprocess.subprocess.run", _fake_run)
    run_gmx_command(["--version"])
    env = captured["env"]
    assert isinstance(env, dict)
    assert env.get("LC_NUMERIC") == "C"


def test_run_gmx_command_explicit_stdin_is_passed_through(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("gmx_agent.backends.gmx_subprocess.gmx_executable", lambda: "gmx")
    captured: dict[str, object] = {}

    def _fake_run(*_args: object, **kwargs: object) -> SimpleNamespace:
        captured["input"] = kwargs.get("input")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("gmx_agent.backends.gmx_subprocess.subprocess.run", _fake_run)
    run_gmx_command(["make_ndx"], stdin="q\n")
    assert captured["input"] == "q\n"
