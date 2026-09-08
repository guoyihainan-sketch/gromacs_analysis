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

The `solvated_system` fixture is also where multi-molecule span grouping gets
exercised against real skills (501 fragments over 1660 atoms). The bundled
demo `PSF` is a single fragment, so `--demo` never reaches the grouping path
at integration level; swapping the demo data for a solvated system is the
only way to close that and is not worth it for a pre-check.

Deliberately not gated on "does `Params` have a `demo` field" or any other
duck-typed heuristic (see `test_unit_contract.py::_skill_supports_demo` for
the anti-pattern this test avoids repeating) -- it calls
`Skill.pbc_check_inputs()` directly, an explicit part of the `Skill`
contract itself.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend
from gmx_agent.core.pbc import WHOLE_SYSTEM_SELECTION
from gmx_agent.core.skill import Skill
from gmx_agent.skills.discovery import discover_builtin_skills
from gmx_agent.skills.registry import all_skills, get_skill

pytest.importorskip("MDAnalysisTests")

# Not any skill's default, so a `PbcCheckInputs` carrying it can only have got
# it by being threaded through from the params the skill will actually run on.
PLUMBING_PROBE_SELECTION = "backbone and resid 1-10"

# Parametrisation is resolved at collection time, before any other test module
# has necessarily imported a skill package.
discover_builtin_skills()


def _skills_overriding_pbc_check_inputs() -> list[str]:
    return sorted(
        name
        for name, skill_cls in all_skills().items()
        if skill_cls.pbc_check_inputs is not Skill.pbc_check_inputs
    )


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

        warnings = backend.check_pbc(
            topology=check_inputs.topology,
            trajectory=check_inputs.trajectory,
            selection=check_inputs.selection,
        )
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


def test_the_plumbing_guard_below_covers_every_skill_that_checks_pbc() -> None:
    """Non-vacuity guard: parametrising over an empty list runs zero tests."""
    assert set(_skills_overriding_pbc_check_inputs()) >= {
        "rmsd",
        "rmsf",
        "hbond",
        "gyrate",
        "pca",
        "end2end",
    }


@pytest.mark.parametrize("skill_name", _skills_overriding_pbc_check_inputs())
def test_every_pbc_checking_skill_flags_a_solute_broken_across_the_boundary(
    skill_name: str, solvated_system: Callable[..., tuple[Path, Path]]
) -> None:
    """A solute split across the periodic boundary corrupts every quantity
    these skills compute, so no skill may be blind to it -- including one
    like `hbond` that analyses the whole system and therefore declares no
    selection of its own.
    """
    topology, trajectory = solvated_system(broken_protein=True)
    skill_cls: type[Skill[Any]] = get_skill(skill_name)
    params = skill_cls.Params(topology=topology, trajectory=trajectory)

    check_inputs = skill_cls().pbc_check_inputs(params)

    assert check_inputs is not None
    warnings = MDAnalysisBackend().check_pbc(
        topology=check_inputs.topology,
        trajectory=check_inputs.trajectory,
        selection=check_inputs.selection,
    )
    assert any("molecule maximum span" in warning for warning in warnings), warnings


@pytest.mark.parametrize("connectivity", ["none", "partial"])
@pytest.mark.parametrize("skill_name", _skills_overriding_pbc_check_inputs())
def test_no_skill_silently_passes_a_broken_solute_on_a_topology_without_usable_bonds(
    skill_name: str, connectivity: str, solvated_system: Callable[..., tuple[Path, Path]]
) -> None:
    """`--topology` advertises .psf/.gro/.pdb and two of those three carry no
    usable connectivity: a `.gro` has no bonds at all, and an ordinary `.pdb`
    has CONECT for its ligand only. Neither may cost a skill its detection.

    A skill that names a selection can still be answered exactly -- the
    bounding box of the atoms it analyses needs no bond records. A
    whole-system skill cannot, and must then be told the criterion was
    skipped rather than handed an all-clear.
    """
    topology, trajectory = solvated_system(broken_protein=True, connectivity=connectivity)
    skill_cls: type[Skill[Any]] = get_skill(skill_name)
    params = skill_cls.Params(topology=topology, trajectory=trajectory)

    check_inputs = skill_cls().pbc_check_inputs(params)

    assert check_inputs is not None
    warnings = MDAnalysisBackend().check_pbc(
        topology=check_inputs.topology,
        trajectory=check_inputs.trajectory,
        selection=check_inputs.selection,
    )
    expected = (
        "identify individual molecules"
        if check_inputs.selection == WHOLE_SYSTEM_SELECTION
        else "molecule maximum span"
    )
    assert any(expected in warning for warning in warnings), warnings


@pytest.mark.parametrize("skill_name", _skills_overriding_pbc_check_inputs())
def test_pbc_check_inputs_carries_the_selection_the_skill_will_analyse(
    skill_name: str,
) -> None:
    """The span heuristic measures whatever group it is handed, so every skill
    must hand it the group it actually analyses. A skill that quietly falls
    back to the whole-system default turns its own PBC pre-check into a
    measurement of the solvent box.
    """
    skill_cls: type[Skill[Any]] = get_skill(skill_name)
    has_selection = "selection" in skill_cls.Params.model_fields
    params = skill_cls.Params(
        demo=True,
        **({"selection": PLUMBING_PROBE_SELECTION} if has_selection else {}),
    )

    check_inputs = skill_cls().pbc_check_inputs(params)

    assert check_inputs is not None
    expected = PLUMBING_PROBE_SELECTION if has_selection else WHOLE_SYSTEM_SELECTION
    assert check_inputs.selection == expected
