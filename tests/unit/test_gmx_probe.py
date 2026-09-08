"""GROMACS availability probe (ticket 10)."""

import subprocess

import pytest

from gmx_agent.backends.gmx_subprocess import gmx_executable, probe_gmx_available
from gmx_agent.backends.resolution import resolve_run_backend
from gmx_agent.core.capability import Capability


@pytest.fixture(autouse=True)
def _clear_gmx_probe_cache() -> None:
    probe_gmx_available.cache_clear()


def test_probe_gmx_available_never_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("gmx_agent.backends.gmx_subprocess.gmx_executable", lambda: None)
    assert probe_gmx_available() is False

    def _boom() -> str:
        raise OSError("broken")

    monkeypatch.setattr("gmx_agent.backends.gmx_subprocess.gmx_executable", _boom)
    assert probe_gmx_available() is False


def test_gmx_executable_tries_gmx_mpi_when_which_gmx_raises_oserror(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """shutil.which raising OSError for the 'gmx' candidate must not
    short-circuit the whole search: 'gmx_mpi' is still a candidate worth
    trying."""

    fake_gmx_mpi_path = "fake-" + "usr-bin-gmx-mpi"

    def fake_which(candidate: str) -> str | None:
        if candidate == "gmx":
            raise OSError("broken PATH entry")
        if candidate == "gmx_mpi":
            return fake_gmx_mpi_path
        return None

    monkeypatch.setattr("gmx_agent.backends.gmx_subprocess.shutil.which", fake_which)

    assert gmx_executable() == fake_gmx_mpi_path


def test_probe_gmx_available_spawns_version_once(monkeypatch: pytest.MonkeyPatch) -> None:
    probe_gmx_available.cache_clear()
    runs: list[list[str]] = []

    def fake_run(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        runs.append(list(argv))
        return subprocess.CompletedProcess(argv, returncode=1)

    fake_gmx = "fake-" + "usr-bin-gmx"
    monkeypatch.setattr("gmx_agent.backends.gmx_subprocess.gmx_executable", lambda: fake_gmx)
    monkeypatch.setattr("gmx_agent.backends.gmx_subprocess.subprocess.run", fake_run)

    resolve_run_backend(
        "gmx",
        prefer_gmx=True,
        required_capabilities=frozenset({Capability.RMSD}),
    )
    assert len(runs) == 1
    assert runs[0] == [fake_gmx, "--version"]
