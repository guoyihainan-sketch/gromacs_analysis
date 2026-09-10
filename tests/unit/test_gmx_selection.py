"""GROMACS selection-string mapping and approximation warnings (ticket 08)."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from gmx_agent.backends.gmx_selection import (
    approximate_selection_warning,
    rmsd_group_names,
    rmsf_group_name,
)
from gmx_agent.backends.gmx_subprocess import GmxCommandResult


def test_rmsd_group_names_protein_and_name_ca_fits_on_c_alpha() -> None:
    """Both backends must superpose on the same atoms as the RMSD selection.

    MDAnalysis ``rms.RMSD(..., select=selection)`` fits on CA when the
    selection is ``protein and name CA``. gmx ``fit`` / ``rmsd`` groups
    must both be ``C-alpha``, not ``Backbone`` then ``C-alpha``.
    """
    assert rmsd_group_names("protein and name CA") == ("C-alpha", "C-alpha")


def test_rmsf_group_name_protein_and_name_ca_maps_to_c_alpha() -> None:
    assert rmsf_group_name("protein and name CA") == "C-alpha"


def test_approximate_selection_warning_for_boolean_selections() -> None:
    message = approximate_selection_warning("protein and name CA")
    assert message is not None
    assert "protein and name CA" in message
    assert "MDAnalysis" in message


def test_approximate_selection_warning_for_name_ca_without_boolean() -> None:
    message = approximate_selection_warning("name CA")
    assert message is not None
    assert "C-alpha" in message


def test_approximate_selection_warning_absent_for_simple_protein() -> None:
    assert approximate_selection_warning("protein") is None


def test_gmx_backend_logs_selection_warning(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    from gmx_agent.backends.gmx_backend import GmxBackend
    from gmx_agent.backends.gmx_subprocess import GmxCommandResult

    top = tmp_path / "system.tpr"
    top.write_text("stub")
    ndx = tmp_path / "system.ndx"
    ndx.write_text("[ Protein ]\n 1\n[ Backbone ]\n 2\n[ C-alpha ]\n 3\n")
    traj = tmp_path / "traj.xtc"
    traj.write_text("stub")

    def fake_run(
        args: list[str],
        *,
        stdin: str,
        timeout_s: float | None = None,
        capture_max_bytes: int | None = None,
        cwd: Path | None = None,
    ) -> GmxCommandResult:
        out_xvg = Path(args[args.index("-o") + 1])
        out_xvg.write_text("0.0 0.1\n")
        return GmxCommandResult(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("gmx_agent.backends.gmx_backend.run_gmx_command", fake_run)

    caplog.set_level(logging.WARNING, logger="gmx_agent.backends.gmx_backend")
    GmxBackend().compute_rmsd(topology=top, trajectory=traj, selection="protein and name CA")
    assert any("approximate index-group mapping" in record.message for record in caplog.records)
