"""Integration test: invoke the installed `gmxa` console script as a subprocess.

Unlike tests/unit/test_cli.py (Typer's in-process CliRunner), this exercises
packaging: that `gmxa` is a real, discoverable executable produced by the
project's entry-point metadata, not just an importable Python function.
"""

import shutil
import subprocess
from importlib import metadata as importlib_metadata


def _gmxa_executable() -> str:
    path = shutil.which("gmxa")
    if path is None:
        raise RuntimeError(
            "'gmxa' console script not found on PATH; is the package installed (uv sync)?"
        )
    return path


def test_installed_entrypoint_version_flag_exits_zero_and_prints_version() -> None:
    result = subprocess.run(
        [_gmxa_executable(), "--version"],
        capture_output=True,
        text=True,
        timeout=10,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == importlib_metadata.version("gmx-agent")


def test_installed_entrypoint_help_exits_zero() -> None:
    result = subprocess.run(
        [_gmxa_executable(), "--help"],
        capture_output=True,
        text=True,
        timeout=10,
    )

    assert result.returncode == 0, result.stderr
