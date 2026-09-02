"""MDAnalysisBackend seam: the one place MDAnalysis-specific exceptions get
translated into the framework's error taxonomy.

classify() (core/errors.py) deliberately has no MDAnalysis-specific case --
translation happens here instead, where MDAnalysis is already imported.
"""

from pathlib import Path

import pytest

from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend
from gmx_agent.core.errors import UserInputError

pytest.importorskip("MDAnalysisTests")


def test_bad_selection_syntax_is_reported_as_actionable_user_input_error() -> None:
    from MDAnalysis.tests.datafiles import DCD, PSF

    backend = MDAnalysisBackend()

    with pytest.raises(UserInputError, match="--selection"):
        backend.compute_rmsd(
            topology=Path(PSF),
            trajectory=Path(DCD),
            selection="totally not valid @@@ syntax(((",
        )
