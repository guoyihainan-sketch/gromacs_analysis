"""Safe GROMACS subprocess invocation (FR-BE-5).

All calls use argv lists — never ``shell=True`` — and always carry a timeout.
"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass

from gmx_agent.core.errors import BackendError

DEFAULT_GMX_TIMEOUT_S = 3600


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
            return None
        if resolved:
            return resolved
    return None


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
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return completed.returncode == 0


def run_gmx_command(
    args: list[str],
    *,
    stdin: str | None = None,
    timeout_s: int = DEFAULT_GMX_TIMEOUT_S,
    cwd: str | None = None,
) -> GmxCommandResult:
    executable = gmx_executable()
    if executable is None:
        raise BackendError("GROMACS (gmx) is not installed or not on PATH")

    try:
        completed = subprocess.run(
            [executable, *args],
            input=stdin,
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            cwd=cwd,
        )
    except subprocess.TimeoutExpired as exc:
        raise BackendError(f"gmx {' '.join(args)} timed out after {timeout_s}s") from exc
    except OSError as exc:
        raise BackendError(f"failed to launch gmx {' '.join(args)}: {exc}") from exc

    return GmxCommandResult(
        returncode=completed.returncode,
        stdout=completed.stdout,
        stderr=completed.stderr,
    )
