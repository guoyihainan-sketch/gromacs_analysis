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

import tomllib
from pathlib import Path

import pytest

from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend
from gmx_agent.backends.xvg import parse_xvg_text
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


@pytest.mark.xfail(strict=True, reason="ticket 17 numeric gmx↔MDA parity is not closed")
def test_rmsd_dual_backend_numeric_parity(real_system_dir: Path) -> None:
    """Kept (not deleted): README's verified-against-gmx tier points here.

    Unconditional skip after the fixture passed was worse than an honest
    xfail — with the env set the comparison now actually runs.
    """
    reference = real_system_dir / "benchmarks" / "rmsd.xvg"
    assert reference.is_file(), f"missing GROMACS reference {reference}"
    meta = tomllib.loads((real_system_dir / "system.meta.toml").read_text(encoding="utf-8"))
    topology = Path(str(meta["topology"]))
    trajectory = Path(str(meta["trajectory"]))
    gmx_series = parse_xvg_text(reference.read_text(encoding="utf-8"))
    mda = MDAnalysisBackend().compute_rmsd(topology=topology, trajectory=trajectory)
    assert len(mda.rmsd_nm) == len(gmx_series.primary_y)
    paired = zip(mda.rmsd_nm, gmx_series.primary_y, strict=True)
    peak = max(abs(left - right) for left, right in paired)
    assert peak < 1e-3
