"""MDAnalysisBackend.compute_hbonds seam: hydrogen-bond counts and pair ranking."""

from pathlib import Path

import numpy as np
import pytest

from gmx_agent.backends import mdanalysis_backend as backend_module
from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend
from gmx_agent.core.errors import UserInputError


def test_compute_hbonds_returns_positive_counts_and_ranked_pairs() -> None:
    from MDAnalysis.tests.datafiles import DCD, PSF

    backend = MDAnalysisBackend()

    result = backend.compute_hbonds(
        topology=Path(PSF),
        trajectory=Path(DCD),
        distance_cutoff_nm=0.3,
        angle_cutoff_deg=150.0,
        top_n_pairs=5,
    )

    assert len(result.hbond_count) == 98
    assert all(count > 0 for count in result.hbond_count)
    assert 80 < result.hbond_count[0] < 150
    assert len(result.top_pairs) == 5
    assert result.top_pairs[0].occurrence_count >= result.top_pairs[-1].occurrence_count


def test_compute_hbonds_accumulates_by_frame_number_not_by_list_index(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`results.hbonds[:, 0]` is MDAnalysis's absolute frame number, not
    necessarily a 0-based position into a `range(n_frames)` list. Using it
    to index a preallocated list (`counts[frame] += 1`) only worked because
    `start`/`stop` are never passed to `analysis.run()`. A frame number
    outside `range(n_frames)` (as could occur if that changes) must not
    raise `IndexError`.
    """
    from MDAnalysis.tests.datafiles import DCD, PSF

    fake_hbonds = np.array(
        [
            [0, 10, 20, 30, 1.0, 1.0, 1.0],
            [0, 11, 21, 31, 1.0, 1.0, 1.0],
            [97, 10, 20, 30, 1.0, 1.0, 1.0],
            [999, 10, 20, 30, 1.0, 1.0, 1.0],  # out of range for n_frames=98
        ]
    )

    class _FakeResults:
        hbonds = fake_hbonds

    def _fake_run(self: object, **kwargs: object) -> object:
        self.results = _FakeResults()  # type: ignore[attr-defined]
        return self

    monkeypatch.setattr(backend_module.HydrogenBondAnalysis, "run", _fake_run)

    backend = MDAnalysisBackend()
    result = backend.compute_hbonds(topology=Path(PSF), trajectory=Path(DCD))

    assert len(result.hbond_count) == 98
    assert result.hbond_count[0] == 2
    assert result.hbond_count[97] == 1
    assert sum(result.hbond_count) == 3


def _write_pdb_like_trajectory(tmp_path: Path) -> tuple[Path, Path]:
    import MDAnalysis as mda  # noqa: N813
    from MDAnalysis.coordinates.DCD import DCDWriter
    from MDAnalysis.coordinates.memory import MemoryReader

    n_atoms = 3
    topology = tmp_path / "no_charges.pdb"
    trajectory = tmp_path / "no_charges.dcd"
    frame = np.array(
        [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]],
        dtype=np.float32,
    )
    universe = mda.Universe.empty(n_atoms=n_atoms, n_residues=1, atom_resindex=[0] * n_atoms)
    universe.add_TopologyAttr("name", ["N", "H", "O"])
    universe.add_TopologyAttr("resname", ["GLY"])
    universe.load_new(frame.reshape(1, n_atoms, 3), format=MemoryReader)
    universe.atoms.write(topology)

    with DCDWriter(str(trajectory), n_atoms) as writer:
        for _ts in universe.trajectory:
            writer.write(universe)
    return topology, trajectory


def test_compute_hbonds_topology_without_charges_or_bonds_is_user_input_error(
    tmp_path: Path,
) -> None:
    topology, trajectory = _write_pdb_like_trajectory(tmp_path)

    with pytest.raises(UserInputError, match=r"(?i)(tpr|psf).*(charges|bonds)") as captured:
        MDAnalysisBackend().compute_hbonds(topology=topology, trajectory=trajectory)

    message = str(captured.value)
    assert "charges" in message.lower()
    assert "bonds" in message.lower()
