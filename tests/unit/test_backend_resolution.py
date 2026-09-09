"""Backend selection and graceful fallback (ticket 11)."""

from __future__ import annotations

import itertools

import pytest

import gmx_agent.skills  # noqa: F401
from gmx_agent.backends.gmx_backend import GmxBackend
from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend
from gmx_agent.backends.resolution import resolve_backend_for_plan, resolve_run_backend
from gmx_agent.config.settings import Settings
from gmx_agent.core.capability import Capability
from gmx_agent.core.dag import build_execution_plan
from gmx_agent.core.errors import BackendError
from gmx_agent.skills.registry import get_skill


@pytest.mark.parametrize(
    ("gmx_installed", "prefer_gmx", "requested", "gmx_can_satisfy"),
    list(
        itertools.product(
            [False, True],
            [False, True],
            ["auto", "gmx"],
            [True, False],
        )
    ),
)
def test_auto_and_gmx_selection_matrix(
    monkeypatch: pytest.MonkeyPatch,
    gmx_installed: bool,
    prefer_gmx: bool,
    requested: str,
    gmx_can_satisfy: bool,
) -> None:
    monkeypatch.setattr("gmx_agent.backends.resolution.probe_gmx_available", lambda: gmx_installed)
    required = frozenset({Capability.RMSD}) if gmx_can_satisfy else frozenset({Capability.HBOND})

    if requested == "gmx" and (not gmx_installed or not gmx_can_satisfy):
        resolution = resolve_run_backend(
            requested, prefer_gmx=prefer_gmx, required_capabilities=required
        )
        assert isinstance(resolution.backend, MDAnalysisBackend)
        assert resolution.warnings
        assert "fell back" in resolution.warnings[0]
        return

    if requested == "auto":
        use_gmx = gmx_installed and prefer_gmx and gmx_can_satisfy
        resolution = resolve_run_backend(
            requested, prefer_gmx=prefer_gmx, required_capabilities=required
        )
        if use_gmx:
            assert isinstance(resolution.backend, GmxBackend)
        else:
            assert isinstance(resolution.backend, MDAnalysisBackend)
        return

    resolution = resolve_run_backend(
        requested, prefer_gmx=prefer_gmx, required_capabilities=required
    )
    assert isinstance(resolution.backend, GmxBackend)


def test_gmx_selected_when_probe_reports_available(monkeypatch: pytest.MonkeyPatch) -> None:
    """Positive half: probe is True, not patched to False.

    An always-fallback bug would pass the existing False-only CLI test.
    """

    class AvailableGmx(GmxBackend):
        pass

    fake = AvailableGmx()
    monkeypatch.setattr("gmx_agent.backends.resolution.probe_gmx_available", lambda: True)
    monkeypatch.setattr(
        "gmx_agent.backends.resolution.resolve_backend",
        lambda name: fake if name == GmxBackend.name else MDAnalysisBackend(),
    )

    resolution = resolve_run_backend(
        "gmx",
        prefer_gmx=False,
        required_capabilities=frozenset({Capability.RMSD}),
    )
    assert resolution.backend is fake
    assert resolution.warnings == ()


@pytest.mark.requires_data
def test_gmx_selected_when_binary_is_on_path() -> None:
    from gmx_agent.backends.gmx_subprocess import probe_gmx_available

    if not probe_gmx_available():
        pytest.skip("GROMACS (gmx) is not installed or not on PATH")
    resolution = resolve_run_backend(
        "gmx",
        prefer_gmx=True,
        required_capabilities=frozenset({Capability.RMSD}),
    )
    assert isinstance(resolution.backend, GmxBackend)
    assert resolution.warnings == ()


def test_mdanalysis_explicit_never_falls_back() -> None:
    resolution = resolve_run_backend(
        "mdanalysis",
        prefer_gmx=True,
        required_capabilities=frozenset({Capability.RMSD}),
    )
    assert isinstance(resolution.backend, MDAnalysisBackend)
    assert resolution.warnings == ()


def test_resolve_backend_for_plan_honors_backend_choice() -> None:
    plan = build_execution_plan(["rmsd"], get_skill=get_skill)
    settings = Settings(default_backend="mdanalysis")
    resolution = resolve_backend_for_plan(plan, settings, "gmx")
    assert resolution.requested == "gmx"


def test_no_third_backend_when_mdanalysis_cannot_satisfy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("gmx_agent.backends.resolution.probe_gmx_available", lambda: False)

    class EmptyBackend(MDAnalysisBackend):
        capabilities = frozenset()

    monkeypatch.setattr(
        "gmx_agent.backends.resolution.resolve_backend",
        lambda name: EmptyBackend() if name == "mdanalysis" else GmxBackend(),
    )

    with pytest.raises(BackendError, match="mdanalysis"):
        resolve_run_backend(
            "gmx",
            prefer_gmx=False,
            required_capabilities=frozenset({Capability.RMSD}),
        )
