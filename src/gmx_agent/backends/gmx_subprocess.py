"""Safe GROMACS subprocess invocation (FR-BE-5).

All calls use argv lists — never ``shell=True`` — and always carry a timeout.
"""

from __future__ import annotations

import functools
import shutil
import subprocess
from dataclasses import dataclass

from gmx_agent.config.child_env import child_env
from gmx_agent.config.settings import Settings
from gmx_agent.core.errors import BackendError

DEFAULT_GMX_TIMEOUT_S = 600
DEFAULT_GMX_CAPTURE_MAX_BYTES = 1_048_576


@dataclass(frozen=True)
class GmxCommandResult:
    returncode: int
    stdout: str
    stderr: str


def gmx_executable() -> str | None:
    for candidate in ("gmx", "gmx_mpi"):
        try:
            resolved = shutil.which(candidate)
        except OSError:
            continue  # this candidate's lookup failed; the next one may still resolve
        if resolved:
            return resolved
    return None


def truncate_captured_output(text: str, *, max_bytes: int) -> str:
    """Keep head and tail when ``text`` exceeds ``max_bytes`` UTF-8 bytes."""
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    keep_each = max_bytes // 2
    head = encoded[:keep_each].decode("utf-8", errors="replace")
    tail = encoded[-keep_each:].decode("utf-8", errors="replace")
    omitted = len(encoded) - max_bytes
    return f"{head}\n... [{omitted} bytes truncated] ...\n{tail}"


def _resolve_timeout_s(timeout_s: int | None, settings: Settings | None) -> int:
    if timeout_s is not None:
        return timeout_s
    if settings is not None:
        return settings.gmx_timeout_s
    return DEFAULT_GMX_TIMEOUT_S


def _resolve_capture_max_bytes(capture_max_bytes: int | None, settings: Settings | None) -> int:
    if capture_max_bytes is not None:
        return capture_max_bytes
    if settings is not None:
        return settings.gmx_capture_max_bytes
    return DEFAULT_GMX_CAPTURE_MAX_BYTES


@functools.lru_cache(maxsize=1)
def probe_gmx_available() -> bool:
    """Return whether a ``gmx`` binary responds; never raises."""
    try:
        executable = gmx_executable()
    except OSError:
        return False
    if executable is None:
        return False
    try:
        completed = subprocess.run(
            [executable, "--version"],
            check=False,
            capture_output=True,
            timeout=5,
            encoding="utf-8",
            errors="replace",
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return completed.returncode == 0


@functools.lru_cache(maxsize=1)
def gmx_version() -> str | None:
    """Installed GROMACS version string, or None when gmx is unavailable."""
    try:
        executable = gmx_executable()
    except OSError:
        return None
    if executable is None:
        return None
    try:
        completed = subprocess.run(
            [executable, "--version"],
            check=False,
            capture_output=True,
            timeout=5,
            encoding="utf-8",
            errors="replace",
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    for line in completed.stdout.splitlines():
        stripped = line.strip()
        if stripped.lower().startswith("gromacs version:"):
            return stripped.split(":", 1)[1].strip() or None
    return None


def run_gmx_command(
    args: list[str],
    *,
    stdin: str | None = None,
    timeout_s: int | None = None,
    capture_max_bytes: int | None = None,
    cwd: str | None = None,
    settings: Settings | None = None,
) -> GmxCommandResult:
    executable = gmx_executable()
    if executable is None:
        raise BackendError("GROMACS (gmx) is not installed or not on PATH")

    resolved_timeout_s = _resolve_timeout_s(timeout_s, settings)
    resolved_capture_max_bytes = _resolve_capture_max_bytes(capture_max_bytes, settings)

    try:
        completed = subprocess.run(
            [executable, *args],
            input=stdin if stdin is not None else "",
            check=False,
            capture_output=True,
            timeout=resolved_timeout_s,
            cwd=cwd,
            env=child_env(),
            encoding="utf-8",
            errors="replace",
        )
    except subprocess.TimeoutExpired as exc:
        raise BackendError(f"gmx {' '.join(args)} timed out after {resolved_timeout_s}s") from exc
    except OSError as exc:
        raise BackendError(f"failed to launch gmx {' '.join(args)}: {exc}") from exc

    return GmxCommandResult(
        returncode=completed.returncode,
        stdout=truncate_captured_output(
            completed.stdout,
            max_bytes=resolved_capture_max_bytes,
        ),
        stderr=truncate_captured_output(
            completed.stderr,
            max_bytes=resolved_capture_max_bytes,
        ),
    )
