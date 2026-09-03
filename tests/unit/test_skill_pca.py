"""Skill.run() contract seam for pca: call run() with a constructed
context and params, assert on the returned SkillResult. Public interface
only -- mirrors tests/unit/test_skill_rmsf.py's structure.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend
from gmx_agent.config.settings import Settings
from gmx_agent.core.artifact import ArtifactStore
from gmx_agent.core.errors import UserInputError
from gmx_agent.core.skill import SkillContext, SkillStatus
from gmx_agent.skills.pca import PcaParams, PcaSkill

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


def test_demo_run_reports_variance_fractions_and_cumulated_variance(ctx: SkillContext) -> None:
    result = PcaSkill().run(ctx, PcaParams(demo=True, n_components=5))

    assert result.skill == "pca"
    assert result.status == SkillStatus.OK
    assert result.backend_used == "mdanalysis"
    assert result.duration_s > 0

    assert result.metrics["n_components"].value == 5
    assert result.metrics["n_frames"].value == 98

    fractions = [
        float(result.metrics[f"pc{index}_variance_fraction"].value) for index in range(1, 6)
    ]
    cumulative = [
        float(result.metrics[f"pc{index}_cumulated_variance"].value) for index in range(1, 6)
    ]

    assert sum(fractions) == pytest.approx(cumulative[-1], abs=1e-9)
    assert fractions == sorted(fractions, reverse=True)
    assert cumulative == sorted(cumulative)
    assert cumulative[-1] <= 1.0 + 1e-9

    # `variance_fraction` must be the true, full-spectrum contribution of
    # each component (matching cumulated_variance's own normalization), not
    # renormalized to sum to 1 over just the retained `n_components`. PC1
    # has no earlier component, so its fraction equals its own cumulative
    # value exactly.
    assert fractions[0] == pytest.approx(0.892400, abs=1e-4)
    assert cumulative[0] == pytest.approx(0.892400, abs=1e-4)


def test_variance_fraction_is_independent_of_n_components(ctx: SkillContext) -> None:
    """Regression guard for the bug where `variance_fraction` was normalized
    to the sum over the *retained* components: shrinking `n_components`
    changed `pc1_variance_fraction` (up to reporting 100% at n_components=1)
    even though PC1's real contribution to the full-spectrum variance can't
    change. `cumulated_variance` is MDAnalysis's own full-spectrum figure and
    was never affected by this bug, so it is the independent source of truth
    here.
    """
    result_few = PcaSkill().run(ctx, PcaParams(demo=True, n_components=1))
    result_many = PcaSkill().run(ctx, PcaParams(demo=True, n_components=5))

    assert result_few.metrics["pc1_variance_fraction"].value == pytest.approx(
        result_many.metrics["pc1_variance_fraction"].value, abs=1e-9
    )
    assert result_few.metrics["pc1_variance_fraction"].value == pytest.approx(
        result_few.metrics["pc1_cumulated_variance"].value, abs=1e-9
    )


def test_demo_run_produces_variance_and_projection_artifacts(ctx: SkillContext) -> None:
    result = PcaSkill().run(ctx, PcaParams(demo=True, n_components=5))

    assert len(result.artifacts) == 4
    kinds = {artifact.kind for artifact in result.artifacts}
    assert kinds == {"pca_variance", "pca_projection", "table", "plot"}

    variance = next(artifact for artifact in result.artifacts if artifact.kind == "pca_variance")
    projection = next(
        artifact for artifact in result.artifacts if artifact.kind == "pca_projection"
    )
    assert variance.producer == "pca"
    assert projection.producer == "pca"
    assert variance.units is None
    assert projection.units == "nm"
    assert (ctx.run_dir / variance.path).exists()
    assert (ctx.run_dir / projection.path).exists()

    assert ctx.artifacts.get("pca_variance") is variance
    assert ctx.artifacts.get("pca_projection") is projection


def test_request_frame_parallel_emits_warning_and_runs_serially(ctx: SkillContext) -> None:
    parallel_ctx = SkillContext(
        backend=ctx.backend,
        settings=ctx.settings,
        trace_id=ctx.trace_id,
        run_dir=ctx.run_dir,
        artifacts=ctx.artifacts,
        frame_parallel=True,
    )
    result = PcaSkill().run(parallel_ctx, PcaParams(demo=True))

    assert result.status == SkillStatus.OK
    assert len(result.warnings) == 1
    assert "does not support frame-level parallel" in result.warnings[0]


def test_params_do_not_expose_force_parallel_bypass_flags() -> None:
    forbidden = {"force_serial", "bypass_parallel_check", "force_parallel"}
    assert forbidden.isdisjoint(PcaParams.model_fields)


def test_skill_declares_no_frame_parallel_support() -> None:
    assert PcaSkill.supports_frame_parallel is False


def test_missing_trajectory_path_raises_actionable_user_input_error(
    ctx: SkillContext, tmp_path: Path
) -> None:
    missing = tmp_path / "does-not-exist.xtc"
    params = PcaParams(trajectory=missing, topology=missing)

    with pytest.raises(UserInputError, match="not found"):
        PcaSkill().run(ctx, params)


def test_demo_without_trajectory_or_topology_and_without_demo_flag_is_user_error(
    ctx: SkillContext,
) -> None:
    with pytest.raises(UserInputError):
        PcaSkill().run(ctx, PcaParams())
