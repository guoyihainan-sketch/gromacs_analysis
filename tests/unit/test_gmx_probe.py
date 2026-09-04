"""GROMACS availability probe (ticket 10)."""

from gmx_agent.backends.gmx_subprocess import probe_gmx_available


def test_probe_gmx_available_never_raises(monkeypatch) -> None:
    monkeypatch.setattr("gmx_agent.backends.gmx_subprocess.gmx_executable", lambda: None)
    assert probe_gmx_available() is False

    def _boom() -> str:
        raise OSError("broken")

    monkeypatch.setattr("gmx_agent.backends.gmx_subprocess.gmx_executable", _boom)
    assert probe_gmx_available() is False
