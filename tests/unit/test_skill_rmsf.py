"""Skill.run() contract seam for rmsf: call run() with a constructed
context and params, assert on the returned SkillResult. Public interface
only -- mirrors tests/unit/test_skill_rmsd.py's structure.

The demo trajectory is MDAnalysis's own bundled AdK dataset (PSF/DCD, from
the MDAnalysisTests package): 214 residues under the default `protein and
name CA` selection is a documented fact about that fixture, not something
this code computes.

`rmsf_mean`/`rmsf_max`/`rmsf_min`/`rmsf_std` and the flexible regions are
checked against literals obtained by running MDAnalysis's own
`analysis.rms.RMSF` directly in an independent script (not by re-deriving
the numbers from this codebase).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend
from gmx_agent.config.settings import Settings
from gmx_agent.core.artifact import ArtifactStore
from gmx_agent.core.errors import UserInputError
from gmx_agent.core.skill import SkillContext, SkillStatus
from gmx_agent.skills.rmsf import RmsfParams, RmsfSkill

pytest.importorskip("MDAnalysisTests")


@pytest.fixture
def ctx(tmp_path: Path) -> SkillContext:
    return SkillContext(
        backend=MDAnalysisBackend(),
        settings=Settings(),
        trace_id="test-trace",
        run_dir=tmp_path,
        artifacts=ArtifactStore(),
    )


def test_demo_run_reports_correct_units_and_hand_checked_values(ctx: SkillContext) -> None:
    result = RmsfSkill().run(ctx, RmsfParams(demo=True))

    assert result.skill == "rmsf"
    assert result.status == SkillStatus.OK
    assert result.backend_used == "mdanalysis"
    assert result.cache_hit is False
    assert result.duration_s > 0

    assert result.units["rmsf_mean"] == "nm"
    assert result.units["rmsf_max"] == "nm"
    assert result.units["rmsf_min"] == "nm"
    assert result.units["rmsf_std"] == "nm"

    # independent literal: fixed size of the fixture under the default selection
    assert result.metrics["n_residues"].value == 214
    assert result.metrics["n_residues"].render() == "214"

    # Hand-checked against an independent, direct MDAnalysis computation (not this module).
    assert result.metrics["rmsf_mean"].value == pytest.approx(0.198534, abs=1e-4)
    assert result.metrics["rmsf_max"].value == pytest.approx(0.555320, abs=1e-4)
    assert result.metrics["rmsf_min"].value == pytest.approx(0.048781, abs=1e-4)
    assert result.metrics["rmsf_std"].value == pytest.approx(0.125598, abs=1e-4)

    assert result.metrics["n_flexible_regions"].value == 3
    assert result.metrics["flexible_regions"].render() == "33-59, 124-133, 140-157"


def test_demo_run_produces_one_per_residue_artifact_written_under_run_dir(
    ctx: SkillContext,
) -> None:
    result = RmsfSkill().run(ctx, RmsfParams(demo=True))

    assert len(result.artifacts) == 1
    artifact = result.artifacts[0]
    assert artifact.kind == "per_residue"
    assert artifact.producer == "rmsf"
    assert artifact.units == "nm"
    assert (ctx.run_dir / artifact.path).exists()

    assert ctx.artifacts.get("per_residue") is artifact


def test_demo_run_reports_input_files_with_absolute_paths(ctx: SkillContext) -> None:
    result = RmsfSkill().run(ctx, RmsfParams(demo=True))

    assert len(result.input_files) == 2
    for input_file in result.input_files:
        assert input_file.path.is_absolute()
        assert input_file.size_bytes > 0


def test_missing_trajectory_path_raises_actionable_user_input_error(
    ctx: SkillContext, tmp_path: Path
) -> None:
    missing = tmp_path / "does-not-exist.xtc"
    params = RmsfParams(trajectory=missing, topology=missing)

    with pytest.raises(UserInputError, match="not found"):
        RmsfSkill().run(ctx, params)


def test_demo_without_trajectory_or_topology_and_without_demo_flag_is_user_error(
    ctx: SkillContext,
) -> None:
    with pytest.raises(UserInputError):
        RmsfSkill().run(ctx, RmsfParams())
