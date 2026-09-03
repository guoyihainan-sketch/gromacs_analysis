"""Skill.run() contract seam: call run() with a constructed context and params,
assert on the returned SkillResult. Public interface only.

The demo trajectory is MDAnalysis's own bundled AdK dataset (PSF/DCD, from the
MDAnalysisTests package). Two of the assertions below are independent of this
module's own arithmetic:

- `n_frames == 98` is a documented fact about that fixture (MDAnalysis's own
  test suite / user guide), not something this code computes.
- `rmsd_min` is ~0 nm because RMSD of a frame against itself is exactly zero
  by definition, and frame 0 (compared to the frame-0 reference) is the global
  minimum for this trajectory -- true regardless of how the RMSD math is
  implemented.

`rmsd_mean`/`rmsd_max`/`rmsd_std` are checked against literals obtained by
running MDAnalysis's own `analysis.rms.RMSD` directly in an independent
script (the same approach as MDAnalysis's official RMSD user-guide tutorial),
not by re-deriving the numbers from this codebase.
"""

from pathlib import Path

import pytest

from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend
from gmx_agent.config.settings import Settings
from gmx_agent.core.artifact import ArtifactStore
from gmx_agent.core.errors import UserInputError
from gmx_agent.core.skill import SkillContext, SkillStatus
from gmx_agent.skills.rmsd import RmsdParams, RmsdSkill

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
    result = RmsdSkill().run(ctx, RmsdParams(demo=True))

    assert result.skill == "rmsd"
    assert result.status == SkillStatus.OK
    assert result.backend_used == "mdanalysis"
    assert result.cache_hit is False
    assert result.duration_s > 0

    assert result.units["rmsd_mean"] == "nm"
    assert result.units["rmsd_max"] == "nm"
    assert result.units["rmsd_min"] == "nm"
    assert result.units["rmsd_std"] == "nm"

    # independent literal: fixed size of the fixture
    assert result.metrics["n_frames"].value == 98
    assert result.metrics["n_frames"].render() == "98"

    # frame vs. itself is 0 by definition
    assert result.metrics["rmsd_min"].value == pytest.approx(0.0, abs=1e-4)

    # Hand-checked against an independent, direct MDAnalysis computation (not this module).
    assert result.metrics["rmsd_mean"].value == pytest.approx(0.43788399, abs=1e-4)
    assert result.metrics["rmsd_max"].value == pytest.approx(0.68334149, abs=1e-4)
    assert result.metrics["rmsd_std"].value == pytest.approx(0.20334734, abs=1e-4)

    assert result.metrics["converged"].render() == "no"


def test_demo_run_produces_one_timeseries_artifact_written_under_run_dir(
    ctx: SkillContext,
) -> None:
    result = RmsdSkill().run(ctx, RmsdParams(demo=True))

    assert len(result.artifacts) == 3
    kinds = {artifact.kind for artifact in result.artifacts}
    assert kinds == {"timeseries", "table", "plot"}
    artifact = next(a for a in result.artifacts if a.kind == "timeseries")
    assert artifact.kind == "timeseries"
    assert artifact.producer == "rmsd"
    assert artifact.units == "nm"
    assert (ctx.run_dir / artifact.path).exists()

    # ArtifactStore is the same object the skill was handed via ctx --
    # producing an artifact must register it there too.
    assert ctx.artifacts.get("timeseries") is artifact


def test_demo_run_reports_input_files_with_absolute_paths(ctx: SkillContext) -> None:
    result = RmsdSkill().run(ctx, RmsdParams(demo=True))

    assert len(result.input_files) == 2
    for input_file in result.input_files:
        assert input_file.path.is_absolute()
        assert input_file.size_bytes > 0


def test_missing_trajectory_path_raises_actionable_user_input_error(
    ctx: SkillContext, tmp_path: Path
) -> None:
    missing = tmp_path / "does-not-exist.xtc"
    params = RmsdParams(trajectory=missing, topology=missing)

    with pytest.raises(UserInputError, match="not found"):
        RmsdSkill().run(ctx, params)


def test_demo_without_trajectory_or_topology_and_without_demo_flag_is_user_error(
    ctx: SkillContext,
) -> None:
    with pytest.raises(UserInputError):
        RmsdSkill().run(ctx, RmsdParams())
