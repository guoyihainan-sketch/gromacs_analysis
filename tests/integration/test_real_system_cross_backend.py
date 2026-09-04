"""Cross-backend parity on a real system (ticket 17).

These tests never run in CI. On a server that already holds the trajectory,
clone this repo, set ``GMXA_REAL_SYSTEM_DIR`` to a directory containing:

- ``system.meta.toml`` (paths + expected system metadata)
- ``benchmarks/*.xvg`` (GROMACS-native reference outputs from
  ``scripts/prepare_real_system_benchmark.sh``)

Then run::

    uv run pytest tests/integration/test_real_system_cross_backend.py -m requires_data -q
"""

from __future__ import annotations

from pathlib import Path

import pytest

from gmx_agent.config.settings import load_settings

pytestmark = pytest.mark.requires_data


def _real_system_dir() -> Path | None:
    settings = load_settings()
    path = settings.real_system_dir
    if path is None:
        return None
    resolved = path.expanduser()
    return resolved if resolved.is_dir() else None


def _require_real_system_dir() -> Path:
    path = _real_system_dir()
    if path is None:
        pytest.skip(
            "GMXA_REAL_SYSTEM_DIR is unset or not a directory — "
            "run on the server that holds the trajectory and export the path"
        )
    meta = path / "system.meta.toml"
    if not meta.is_file():
        pytest.skip(f"missing {meta}; run scripts/prepare_real_system_benchmark.sh first")
    return path


@pytest.fixture(scope="module")
def real_system_dir() -> Path:
    return _require_real_system_dir()


def test_real_system_directory_is_configured(real_system_dir: Path) -> None:
    assert (real_system_dir / "benchmarks").is_dir()


def test_rmsd_dual_backend_placeholder(real_system_dir: Path) -> None:
    """Implement numeric parity assertions once benchmark .xvg files exist."""
    reference = real_system_dir / "benchmarks" / "rmsd.xvg"
    if not reference.is_file():
        pytest.skip(f"missing GROMACS reference {reference}")
    pytest.skip("ticket 17 numeric parity not implemented yet — scaffold only")
