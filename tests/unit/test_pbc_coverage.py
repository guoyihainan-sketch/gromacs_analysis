"""Guard test: every registered skill either PBC-checks its own trajectory or
explicitly delegates to a required upstream skill that does.

This is the test the ledger's "合并后仍未闭合的缺口" section calls for: `rmsd`
was, for a while, the *only* skill calling `Backend.check_pbc()`, and
`rmsf`/`hbond`/`gyrate`/`pca` each independently forgot to add the same call
when they were built in parallel isolated worktrees that never saw each
other's code. The fix is a single choke point
(`core/orchestrator.py::_pbc_warnings_before_run`, called before every
`skill.run()`) plus this test, which traverses `all_skills()` so a future
skill cannot silently repeat the omission -- it either declares
`pbc_check_inputs()` and gets exercised against a synthetic PBC-violating
trajectory, or it declares no override and this test demands a non-empty
`requires` (i.e. a documented, structural reason it delegates the check to
an upstream skill) rather than accepting the omission on faith.

Deliberately not gated on "does `Params` have a `demo` field" or any other
duck-typed heuristic (see `test_unit_contract.py::_skill_supports_demo` for
the anti-pattern this test avoids repeating) -- it calls
`Skill.pbc_check_inputs()` directly, an explicit part of the `Skill`
contract itself.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend
from gmx_agent.skills.registry import all_skills

pytest.importorskip("MDAnalysisTests")


@pytest.fixture
def pbc_violating_files(tmp_path: Path) -> tuple[Path, Path]:
    """A hand-built two-frame trajectory whose centre of mass jumps by more
    than half the box edge between frames -- guaranteed to trip
    `core.pbc.check_pbc_heuristic`'s centre-of-mass-jump rule regardless of
    which atom selection a skill resolves against (all four atoms move
    together), so this single fixture works for every skill under test.
    """
    import MDAnalysis as mda  # noqa: N813
    from MDAnalysis.coordinates.DCD import DCDWriter
    from MDAnalysis.coordinates.memory import MemoryReader

    topology = tmp_path / "jump.pdb"
    trajectory = tmp_path / "jump.dcd"

    frame_zero = np.array(
        [
            [1.0, 1.0, 1.0],
            [2.0, 1.0, 1.0],
            [1.0, 2.0, 1.0],
            [1.0, 1.0, 2.0],
        ],
        dtype=np.float32,
    )
    frame_one = frame_zero + np.array([30.0, 0.0, 0.0], dtype=np.float32)

    universe = mda.Universe.empty(n_atoms=4, n_residues=1, atom_resindex=[0, 0, 0, 0])
    universe.add_TopologyAttr("resname", ["ALA"])
    universe.add_TopologyAttr("name", ["CA1", "CA2", "CA3", "CA4"])
    universe.load_new(np.stack([frame_zero, frame_one]), format=MemoryReader)
    universe.atoms.write(topology)

    with DCDWriter(str(trajectory), universe.atoms.n_atoms) as writer:
        for _ts in universe.trajectory:
            universe.trajectory.ts.dimensions = [50.0, 50.0, 50.0, 90.0, 90.0, 90.0]
            writer.write(universe)

    return topology, trajectory


def test_every_skill_checks_pbc_or_explicitly_delegates_to_a_required_upstream_skill(
    pbc_violating_files: tuple[Path, Path],
) -> None:
    topology, trajectory = pbc_violating_files
    backend = MDAnalysisBackend()
    checked: list[str] = []
    delegated: list[str] = []

    for name, skill_cls in all_skills().items():
        skill = skill_cls()
        field_names = set(skill_cls.Params.model_fields)
        candidate_kwargs = {"topology": topology, "trajectory": trajectory, "selection": "all"}
        kwargs = {key: value for key, value in candidate_kwargs.items() if key in field_names}
        params = skill_cls.Params(**kwargs)

        check_inputs = skill.pbc_check_inputs(params)
        if check_inputs is None:
            assert skill_cls.requires, (
                f"skill '{name}' declares no pbc_check_inputs() override and no "
                "'requires' -- it neither checks PBC itself nor documents which "
                "upstream skill checks it for it. Either override "
                "pbc_check_inputs() (see rmsd/rmsf/hbond/gyrate/pca) or add the "
                "upstream skill that does to 'requires'."
            )
            delegated.append(name)
            continue

        resolved_topology, resolved_trajectory = check_inputs
        warnings = backend.check_pbc(topology=resolved_topology, trajectory=resolved_trajectory)
        assert warnings, (
            f"skill '{name}' declares pbc_check_inputs() but no warning was "
            "produced for a synthetic PBC-violating trajectory -- either the "
            "override resolves the wrong files, or check_pbc() regressed."
        )
        assert any("gmx trjconv" in warning for warning in warnings)
        checked.append(name)

    # Guards against the test degrading into a no-op if `all_skills()` were
    # ever empty (e.g. a broken discovery import) -- see ticket 02's lesson
    # that over-broad exclusions must never let a guard test pass vacuously.
    assert checked, "no registered skill exercised pbc_check_inputs(); registry discovery broke"
    assert set(checked) >= {"rmsd", "rmsf", "hbond", "gyrate", "pca"}
    assert "fel" in delegated
