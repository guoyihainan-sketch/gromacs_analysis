"""Serial vs frame-parallel numeric equality for parallel-capable skills."""

from __future__ import annotations

from pathlib import Path

import pytest

from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend
from gmx_agent.config.settings import Settings
from gmx_agent.core.artifact import ArtifactStore
from gmx_agent.core.skill import MetricKind, SkillContext
from gmx_agent.skills.gyrate import GyrateParams, GyrateSkill
from gmx_agent.skills.hbond import HbondParams, HbondSkill
from gmx_agent.skills.pca import PcaParams, PcaSkill
from gmx_agent.skills.rmsd import RmsdParams, RmsdSkill
from gmx_agent.skills.rmsf import RmsfParams, RmsfSkill

pytest.importorskip("MDAnalysisTests")


@pytest.fixture
def serial_ctx(tmp_path: Path) -> SkillContext:
    return SkillContext(
        backend=MDAnalysisBackend(),
        settings=Settings(),
        trace_id="test-trace",
        run_dir=tmp_path / "serial",
        artifacts=ArtifactStore(),
        frame_parallel=False,
    )


@pytest.fixture
def parallel_ctx(tmp_path: Path) -> SkillContext:
    return SkillContext(
        backend=MDAnalysisBackend(),
        settings=Settings(),
        trace_id="test-trace",
        run_dir=tmp_path / "parallel",
        artifacts=ArtifactStore(),
        frame_parallel=True,
    )


def _numeric_metric_values(result: object) -> dict[str, float]:
    from gmx_agent.core.skill import SkillResult

    assert isinstance(result, SkillResult)
    numeric: dict[str, float] = {}
    for name, metric in result.metrics.items():
        if metric.kind in {MetricKind.TEXT, MetricKind.BOOLEAN}:
            continue
        numeric[name] = float(metric.value)
    return numeric


def test_rmsd_serial_and_frame_parallel_metrics_match(
    serial_ctx: SkillContext, parallel_ctx: SkillContext
) -> None:
    serial = _numeric_metric_values(RmsdSkill().run(serial_ctx, RmsdParams(demo=True)))
    parallel = _numeric_metric_values(RmsdSkill().run(parallel_ctx, RmsdParams(demo=True)))
    assert serial == pytest.approx(parallel, rel=0, abs=1e-6)


def test_hbond_serial_and_frame_parallel_metrics_match(
    serial_ctx: SkillContext, parallel_ctx: SkillContext
) -> None:
    serial = _numeric_metric_values(HbondSkill().run(serial_ctx, HbondParams(demo=True)))
    parallel = _numeric_metric_values(HbondSkill().run(parallel_ctx, HbondParams(demo=True)))
    assert serial == pytest.approx(parallel, rel=0, abs=1e-6)


def test_gyrate_serial_and_frame_parallel_metrics_match(
    serial_ctx: SkillContext, parallel_ctx: SkillContext
) -> None:
    serial = _numeric_metric_values(GyrateSkill().run(serial_ctx, GyrateParams(demo=True)))
    parallel = _numeric_metric_values(GyrateSkill().run(parallel_ctx, GyrateParams(demo=True)))
    assert serial == pytest.approx(parallel, rel=0, abs=1e-6)


def test_rmsf_frame_parallel_emits_warning_and_matches_serial(
    serial_ctx: SkillContext, parallel_ctx: SkillContext
) -> None:
    serial = RmsfSkill().run(serial_ctx, RmsfParams(demo=True))
    parallel = RmsfSkill().run(parallel_ctx, RmsfParams(demo=True))

    assert len(parallel.warnings) == 1
    assert "does not support frame-level parallel" in parallel.warnings[0]
    assert _numeric_metric_values(serial) == pytest.approx(
        _numeric_metric_values(parallel), rel=0, abs=1e-6
    )


def test_pca_frame_parallel_emits_warning_and_matches_serial(
    serial_ctx: SkillContext, parallel_ctx: SkillContext
) -> None:
    serial = PcaSkill().run(serial_ctx, PcaParams(demo=True, n_components=5))
    parallel = PcaSkill().run(parallel_ctx, PcaParams(demo=True, n_components=5))

    assert len(parallel.warnings) == 1
    assert "does not support frame-level parallel" in parallel.warnings[0]
    assert _numeric_metric_values(serial) == pytest.approx(
        _numeric_metric_values(parallel), rel=0, abs=1e-6
    )
