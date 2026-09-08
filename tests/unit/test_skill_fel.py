"""Skill.run() contract seam for fel: basin detection, missing-pca error, demo run."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend
from gmx_agent.config.settings import Settings
from gmx_agent.core.artifact import ArtifactStore, write_json_artifact
from gmx_agent.core.errors import UserInputError
from gmx_agent.core.skill import SkillContext, SkillStatus
from gmx_agent.skills.fel.skill import FelParams, FelSkill, find_free_energy_basins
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


def test_missing_pca_projection_raises_user_input_error(ctx: SkillContext) -> None:
    with pytest.raises(UserInputError, match="pca"):
        FelSkill().run(ctx, FelParams(demo=True))


def test_pca_with_one_component_raises_user_input_error_not_key_error(ctx: SkillContext) -> None:
    """pca --n-components 1 only writes a 'pc1' projection key (skills/pca/skill.py);
    fel needs a 2D projection. This must surface as UserInputError, not the
    bare KeyError that classify() would otherwise route to InternalError."""
    PcaSkill().run(ctx, PcaParams(demo=True, n_components=1))

    with pytest.raises(UserInputError, match="two-dimensional|2D|n-components"):
        FelSkill().run(ctx, FelParams(demo=True))


def test_bimodal_synthetic_data_yields_two_basins() -> None:
    """Two well-separated Gaussian clusters at (-3,-3) and (3,3) with tight spread
    produce two low-energy basins separated by a higher saddle when binned at 40."""
    rng = np.random.default_rng(42)
    n_per_cluster = 500
    cluster_a = rng.normal(loc=(-3.0, -3.0), scale=0.35, size=(n_per_cluster, 2))
    cluster_b = rng.normal(loc=(3.0, 3.0), scale=0.35, size=(n_per_cluster, 2))
    pc1 = np.concatenate([cluster_a[:, 0], cluster_b[:, 0]])
    pc2 = np.concatenate([cluster_a[:, 1], cluster_b[:, 1]])

    bins = 40
    counts, _, _ = np.histogram2d(pc1, pc2, bins=bins)
    counts = counts.astype(np.float64)
    with np.errstate(divide="ignore", invalid="ignore"):
        normalized = np.where(counts > 0, counts / counts.max(), np.nan)
        energy = -8.314462618e-3 * 300.0 * np.log(normalized)
    energy -= np.nanmin(energy)

    labels, n_basins = find_free_energy_basins(energy, relative_threshold=0.5)
    assert n_basins == 2
    assert labels.shape == energy.shape
    assert set(np.unique(labels)) == {0, 1, 2}


def test_demo_run_with_pca_artifact_produces_free_energy_grid(ctx: SkillContext) -> None:
    PcaSkill().run(ctx, PcaParams(demo=True))
    result = FelSkill().run(ctx, FelParams(demo=True))

    assert result.skill == "fel"
    assert result.status == SkillStatus.OK
    assert result.metrics["min_free_energy_kj_mol"].value == pytest.approx(0.0)
    assert result.metrics["n_frames"].value == 98
    assert result.metrics["n_basins"].value >= 1

    assert len(result.artifacts) == 3
    kinds = {artifact.kind for artifact in result.artifacts}
    assert kinds == {"free_energy_grid", "table", "plot"}
    grid = next(a for a in result.artifacts if a.kind == "free_energy_grid")
    assert grid.kind == "free_energy_grid"
    assert grid.units == "kJ/mol"

    payload = json.loads((ctx.run_dir / grid.path).read_text())
    assert "pc1_bin_edges" in payload
    assert "pc2_bin_edges" in payload
    assert "free_energy_kj_mol" in payload
    assert "basin_labels" in payload
    assert "n_basins" in payload
    assert payload["n_basins"] == int(result.metrics["n_basins"].value)

    energy_rows = payload["free_energy_kj_mol"]
    flat_finite = [v for row in energy_rows for v in row if v is not None]
    assert min(flat_finite) == pytest.approx(0.0)
    assert any(v is None for row in energy_rows for v in row)


def test_skill_declares_pca_dependency_and_produces_grid() -> None:
    assert FelSkill.requires == ("pca",)
    assert FelSkill.produces == ("free_energy_grid", "table", "plot")


def test_nan_bins_serialize_as_null(ctx: SkillContext) -> None:
    projection = write_json_artifact(
        ctx.run_dir,
        kind="pca_projection",
        producer="pca",
        relative_path=Path("artifacts/pca/pca_projection.json"),
        payload={
            "frame_index": [0, 1],
            "projection_nm": {"pc1": [0.0, 1.0], "pc2": [0.0, 1.0]},
        },
        units="nm",
    )
    ctx.artifacts.add(projection)
    result = FelSkill().run(ctx, FelParams(demo=True, bins=2, temperature_k=300.0))
    raw = (ctx.run_dir / result.artifacts[0].path).read_text()
    assert "NaN" not in raw
