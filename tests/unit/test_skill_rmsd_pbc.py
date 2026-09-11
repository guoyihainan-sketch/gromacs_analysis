"""RMSD skill PBC warning seam: synthetic jump triggers warning without failing the run."""

from __future__ import annotations

import inspect
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest
from typer.testing import CliRunner

from gmx_agent.cli.main import app
from gmx_agent.config.settings import Settings
from gmx_agent.core.artifact import ArtifactStore
from gmx_agent.core.orchestrator import run_skill_in_process
from gmx_agent.core.skill import SkillContext, SkillStatus
from gmx_agent.skills.rmsd.skill import RmsdParams, RmsdSkill

runner = CliRunner()


def test_run_skill_in_process_takes_hash_and_parallel_from_skill_context() -> None:
    params = inspect.signature(run_skill_in_process).parameters
    assert "frame_parallel" not in params
    assert "strict_hash" not in params


@pytest.fixture
def pbc_violating_files(tmp_path: Path) -> tuple[Path, Path]:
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

    u = mda.Universe.empty(n_atoms=4, n_residues=1, atom_resindex=[0, 0, 0, 0])
    u.add_TopologyAttr("name", ["CA1", "CA2", "CA3", "CA4"])
    u.load_new(np.stack([frame_zero, frame_one]), format=MemoryReader)
    u.atoms.write(topology)

    with DCDWriter(str(trajectory), u.atoms.n_atoms) as writer:
        for _ts in u.trajectory:
            u.trajectory.ts.dimensions = [50.0, 50.0, 50.0, 90.0, 90.0, 90.0]
            writer.write(u)

    return topology, trajectory


def test_rmsd_skill_emits_pbc_warning_without_failing(
    tmp_path: Path, pbc_violating_files: tuple[Path, Path]
) -> None:
    from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend

    topology, trajectory = pbc_violating_files
    ctx = SkillContext(
        backend=MDAnalysisBackend(),
        settings=Settings(),
        trace_id="pbc-test",
        run_dir=tmp_path,
        artifacts=ArtifactStore(),
        strict_hash=False,
    )

    # The PBC pre-check now happens in the orchestrator (the single choke
    # point every skill run passes through -- see `Skill.pbc_check_inputs`),
    # not inside `RmsdSkill.run()` itself, so this goes through
    # `run_skill_in_process` rather than calling `.run()` directly.
    execution = run_skill_in_process(
        RmsdSkill,
        RmsdParams(topology=topology, trajectory=trajectory, selection="all"),
        skill_ctx=ctx,
    )

    assert execution.result is not None
    assert execution.result.status == SkillStatus.OK
    assert any("gmx trjconv" in warning for warning in execution.result.warnings)


def test_clean_solvated_trajectory_reaches_the_skill_with_no_pbc_warning(
    tmp_path: Path, solvated_system: Callable[..., tuple[Path, Path]]
) -> None:
    """End-to-end shape of the false positive that used to fire on every
    solvated run, asserted where the user meets it: in `SkillResult.warnings`.

    This does not pin the selection plumbing -- the whole-system gate alone
    satisfies it. That contract is guarded per skill in
    `tests/unit/test_pbc_coverage.py`.
    """
    from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend

    topology, trajectory = solvated_system()
    ctx = SkillContext(
        backend=MDAnalysisBackend(),
        settings=Settings(),
        trace_id="pbc-selection-test",
        run_dir=tmp_path,
        artifacts=ArtifactStore(),
        strict_hash=False,
    )

    execution = run_skill_in_process(
        RmsdSkill,
        RmsdParams(topology=topology, trajectory=trajectory),
        skill_ctx=ctx,
    )

    assert execution.result is not None
    assert not any(
        "PBC" in warning or "gmx trjconv" in warning for warning in execution.result.warnings
    )


def test_run_rmsd_with_pbc_violating_trajectory_exits_zero_and_prints_warning(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    pbc_violating_files: tuple[Path, Path],
) -> None:
    topology, trajectory = pbc_violating_files
    monkeypatch.setenv("GMXA_RUN_ROOT", str(tmp_path / "runs"))

    result = runner.invoke(
        app,
        [
            "run",
            "rmsd",
            "--topology",
            str(topology),
            "--trajectory",
            str(trajectory),
            "--selection",
            "all",
        ],
    )

    assert result.exit_code == 0
    assert "warning:" in result.output
    assert "gmx trjconv" in result.output
