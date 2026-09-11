"""Public MDAnalysis selection helper: pca and end2end import it across packages."""

from __future__ import annotations

from pathlib import Path

import MDAnalysis as mda  # noqa: N813
import pytest
from MDAnalysis.tests.datafiles import DCD, PSF

from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend, select_atoms_or_raise
from gmx_agent.config.settings import Settings
from gmx_agent.core.artifact import ArtifactStore
from gmx_agent.core.errors import UserInputError
from gmx_agent.core.skill import SkillContext
from gmx_agent.skills.end2end.skill import End2EndParams, End2EndSkill
from gmx_agent.skills.pca.skill import PcaParams, PcaSkill

_BAD_SELECTION = "totally not valid @@@ syntax((("


def _ctx(tmp_path: Path) -> SkillContext:
    return SkillContext(
        backend=MDAnalysisBackend(),
        settings=Settings(),
        trace_id="test-trace",
        run_dir=tmp_path,
        artifacts=ArtifactStore(),
    )


def test_select_atoms_or_raise_rejects_invalid_selection_as_user_input_error() -> None:
    universe = mda.Universe(PSF, DCD)
    try:
        with pytest.raises(UserInputError):
            select_atoms_or_raise(universe, _BAD_SELECTION)
    finally:
        universe.trajectory.close()


def test_pca_run_rejects_invalid_selection_as_user_input_error(tmp_path: Path) -> None:
    with pytest.raises(UserInputError):
        PcaSkill().run(
            _ctx(tmp_path),
            PcaParams(topology=Path(PSF), trajectory=Path(DCD), selection=_BAD_SELECTION),
        )


def test_end2end_run_rejects_invalid_selection_as_user_input_error(tmp_path: Path) -> None:
    with pytest.raises(UserInputError):
        End2EndSkill().run(
            _ctx(tmp_path),
            End2EndParams(topology=Path(PSF), trajectory=Path(DCD), selection=_BAD_SELECTION),
        )
