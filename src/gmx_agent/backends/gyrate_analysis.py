"""Radius-of-gyration analysis for MDAnalysis trajectories.

MDAnalysis ships no built-in gyration analysis, so this module provides
``GyrateAnalysis``: an ``AnalysisBase`` subclass that declares frame-level
parallelism and aggregates chunked results via ``ResultsGroup``.
"""

from __future__ import annotations

from typing import Any

import numpy as np
from MDAnalysis.analysis.base import AnalysisBase
from MDAnalysis.analysis.results import ResultsGroup

from gmx_agent.core.errors import UserInputError


class GyrateAnalysis(AnalysisBase):  # type: ignore[misc]
    """Per-frame radius of gyration and gyration-tensor eigenvalues.

    For each frame, computes

    .. math::

        R_g = \\sqrt{\\frac{\\sum_i m_i |\\vec{r}_i - \\vec{r}_{com}|^2}{\\sum_i m_i}}

    and the three eigenvalues of the gyration tensor (sorted ascending).
    Exported ``axis1_nm`` / ``axis2_nm`` / ``axis3_nm`` values are the
    square roots of those eigenvalues (ascending). That is not the same
    quantity as ``gmx gyrate`` ``Rgx``/``Rgy``/``Rgz``, which are radii
    of gyration about axes and are typically reported descending.
    Positions are in angstrom internally; callers convert exports to nm.
    """

    _analysis_algorithm_is_parallelizable = True

    @classmethod
    def get_supported_backends(cls) -> tuple[str, ...]:
        return ("serial", "multiprocessing", "dask")

    def __init__(self, atomgroup: Any, **kwargs: Any) -> None:
        super().__init__(atomgroup.universe.trajectory, **kwargs)
        self.atomgroup = atomgroup
        total_mass = float(atomgroup.masses.sum())
        if total_mass <= 0:
            raise UserInputError(
                "total mass of the selected atoms is <= 0; radius of gyration is "
                "undefined. MDAnalysis assigns mass 0 to atom names it cannot map "
                "to an element — check the topology or selection."
            )
        self._weights = atomgroup.masses / total_mass

    def _prepare(self) -> None:
        # ``rg`` is stored as (n_frames, 1) so ``ResultsGroup.ndarray_vstack``
        # can concatenate chunked 1-D per-frame series the same way RMSD does.
        self.results.rg = np.zeros((self.n_frames, 1), dtype=np.float64)
        self.results.gyration_eigenvalues = np.zeros((self.n_frames, 3), dtype=np.float64)

    def _single_frame(self) -> None:
        positions = self.atomgroup.positions.astype(np.float64)
        com = np.average(positions, axis=0, weights=self._weights)
        relative = positions - com
        tensor = np.einsum("i,ij,ik->jk", self._weights, relative, relative)
        # Store gyration-tensor eigenvalues (ascending). Callers export
        # sqrt(λ) as axis1/2/3 — not gmx gyrate's about-axis Rgx/Rgy/Rgz.
        eigenvalues = np.linalg.eigvalsh(tensor)
        sorted_eigenvalues = np.sort(eigenvalues)
        self.results.rg[self._frame_index, 0] = np.sqrt(np.sum(sorted_eigenvalues))
        self.results.gyration_eigenvalues[self._frame_index] = sorted_eigenvalues

    def _conclude(self) -> None:
        pass

    def _get_aggregator(self) -> ResultsGroup:
        return _GYRATE_RESULTS_AGGREGATOR


_GYRATE_RESULTS_AGGREGATOR = ResultsGroup(
    lookup={
        "rg": ResultsGroup.ndarray_vstack,
        "gyration_eigenvalues": ResultsGroup.ndarray_vstack,
    }
)
