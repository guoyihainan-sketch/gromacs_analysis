"""Skill.run() contract seam for fel: basin detection, missing-pca error, demo run."""

from __future__ import annotations

import csv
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
from gmx_agent.skills.pca.skill import PcaParams, PcaSkill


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
    """Two well-separated Gaussian clusters at (-3,-3) and (3,3) (σ=0.25)
    produce two low-energy basins when cells within 5 kJ/mol of the minimum
    (~2 RT at 300 K) are labeled. The gap between the clusters is unsampled.
    """
    rng = np.random.default_rng(42)
    n_per_cluster = 500
    cluster_a = rng.normal(loc=(-3.0, -3.0), scale=0.25, size=(n_per_cluster, 2))
    cluster_b = rng.normal(loc=(3.0, 3.0), scale=0.25, size=(n_per_cluster, 2))
    pc1 = np.concatenate([cluster_a[:, 0], cluster_b[:, 0]])
    pc2 = np.concatenate([cluster_a[:, 1], cluster_b[:, 1]])

    bins = 40
    counts, _, _ = np.histogram2d(pc1, pc2, bins=bins)
    counts = counts.astype(np.float64)
    with np.errstate(divide="ignore", invalid="ignore"):
        normalized = np.where(counts > 0, counts / counts.max(), np.nan)
        energy = -8.314462618e-3 * 300.0 * np.log(normalized)

    labels, n_basins = find_free_energy_basins(energy, above_minimum_kj_mol=5.0)
    assert n_basins == 2
    assert labels.shape == energy.shape
    assert set(np.unique(labels)) == {0, 1, 2}


def test_demo_run_with_pca_artifact_produces_free_energy_grid(ctx: SkillContext) -> None:
    PcaSkill().run(ctx, PcaParams(demo=True))
    result = FelSkill().run(ctx, FelParams(demo=True))

    assert result.skill == "fel"
    assert result.status == SkillStatus.OK
    assert "min_free_energy_kj_mol" not in result.metrics
    # One AdK golden. Grid energies are non-negative after min-normalization.
    assert result.metrics["max_free_energy_kj_mol"].value == pytest.approx(5.186832)
    assert result.metrics["max_free_energy_kj_mol"].value > 0
    assert result.metrics["n_frames"].value == 98
    assert result.metrics["n_basins"].value >= 1


def test_free_energy_is_nonnegative_after_min_normalization(ctx: SkillContext) -> None:
    """Occupancy is normalized to the most populated cell, so ΔF ≥ 0."""
    PcaSkill().run(ctx, PcaParams(demo=True))
    result = FelSkill().run(ctx, FelParams(demo=True))
    assert result.metrics["max_free_energy_kj_mol"].value >= 0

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


@pytest.mark.parametrize(
    ("n_frames", "expected_bins"),
    [
        (100, 10),
        (10000, 50),
        (40000, 60),
    ],
)
def test_default_bins_scale_with_frame_count(
    ctx: SkillContext, n_frames: int, expected_bins: int
) -> None:
    """Auto bins = clamp(int(sqrt(n_frames)/2), 10, 60). Hand-computed literals:
    n=100 → int(10/2)=5 → clamp 10; n=10000 → int(100/2)=50; n=40000 → clamp 60.
    """
    pc1 = [float(index) for index in range(n_frames)]
    pc2 = [0.0] * n_frames
    _add_projection(ctx, pc1, pc2)

    result = FelSkill().run(ctx, FelParams(demo=True))

    grid = next(artifact for artifact in result.artifacts if artifact.kind == "free_energy_grid")
    assert grid.meta["bins"] == expected_bins
    payload = json.loads((ctx.run_dir / grid.path).read_text())
    assert len(payload["pc1_bin_edges"]) == expected_bins + 1
    assert len(payload["pc2_bin_edges"]) == expected_bins + 1


def test_undersampled_projection_emits_a_warning(ctx: SkillContext) -> None:
    """20 frames on an explicit 20×20 grid is below bins²/10 (=40)."""
    n_frames = 20
    pc1 = [float(index) for index in range(n_frames)]
    pc2 = [0.0] * n_frames
    _add_projection(ctx, pc1, pc2)

    result = FelSkill().run(ctx, FelParams(demo=True, bins=20))

    assert result.warnings
    assert any("undersampled" in warning.lower() for warning in result.warnings)


def _add_projection(ctx: SkillContext, pc1: list[float], pc2: list[float]) -> None:
    ctx.artifacts.add(
        write_json_artifact(
            ctx.run_dir,
            kind="pca_projection",
            producer="pca",
            relative_path=Path("artifacts/pca/pca_projection.json"),
            payload={
                "frame_index": list(range(len(pc1))),
                "projection_nm": {"pc1": pc1, "pc2": pc2},
            },
            units="nm",
        )
    )


def _bin_index(edges: list[float], center: float) -> int:
    for index in range(len(edges) - 1):
        if edges[index] <= center <= edges[index + 1]:
            return index
    raise AssertionError(f"{center} is outside {edges[0]}..{edges[-1]}")


def test_csv_rows_agree_with_the_json_grid_on_an_asymmetric_landscape(
    ctx: SkillContext,
) -> None:
    """The JSON grid and the PNG are indexed `[pc1][pc2]`; the CSV must name
    the same cell the same way. An occupancy pattern that is not symmetric
    under swapping the two axes is what makes a transposed CSV detectable.
    """
    pc1 = [0.0, 0.0, 0.0, 0.0, 1.0, 2.0, 3.0]
    pc2 = [0.0, 1.0, 2.0, 3.0, 3.0, 3.0, 3.0]
    _add_projection(ctx, pc1, pc2)

    result = FelSkill().run(ctx, FelParams(demo=True, bins=4))

    grid_artifact = next(a for a in result.artifacts if a.kind == "free_energy_grid")
    payload = json.loads((ctx.run_dir / grid_artifact.path).read_text())
    grid = payload["free_energy_kj_mol"]
    assert grid != np.transpose(np.array(grid, dtype=object)).tolist(), (
        "fixture is axis-symmetric, so a transposed CSV would go unnoticed"
    )

    table_artifact = next(a for a in result.artifacts if a.kind == "table")
    with (ctx.run_dir / table_artifact.path).open(newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert rows

    for row in rows:
        pc1_index = _bin_index(payload["pc1_bin_edges"], float(row["pc1_nm"]))
        pc2_index = _bin_index(payload["pc2_bin_edges"], float(row["pc2_nm"]))
        assert float(row["free_energy_kj_mol"]) == pytest.approx(grid[pc1_index][pc2_index])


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


def test_basin_cutoff_param_changes_n_basins_on_a_known_grid(ctx: SkillContext) -> None:
    """Three wells of 100 counts at (0,0), (2,0), (0,2) and a 10-count bridge
    at (1,0) on a 3×3 histogram. At 300 K the bridge energy is
    -RT ln(10/100) = RT ln(10) ≈ 5.743 kJ/mol (R = 8.314462618e-3 kJ/(mol·K)).
    A 5.0 kJ/mol cutoff leaves three basins; 6.0 merges the bridged pair.
    Default (2 RT ≈ 4.989 kJ/mol at 300 K) stays below the bridge.
    """
    pc1 = [0.0] * 100 + [1.0] * 10 + [2.0] * 100 + [0.0] * 100
    pc2 = [0.0] * 100 + [0.0] * 10 + [0.0] * 100 + [2.0] * 100
    _add_projection(ctx, pc1, pc2)

    tight = FelSkill().run(
        ctx,
        FelParams(demo=True, bins=3, temperature_k=300.0, above_minimum_kj_mol=5.0),
    )
    loose = FelSkill().run(
        ctx,
        FelParams(demo=True, bins=3, temperature_k=300.0, above_minimum_kj_mol=6.0),
    )
    default = FelSkill().run(ctx, FelParams(demo=True, bins=3, temperature_k=300.0))

    assert tight.metrics["n_basins"].value == 3
    assert loose.metrics["n_basins"].value == 2
    assert default.metrics["n_basins"].value == 3
    assert "above_minimum_kj_mol" in FelParams.model_fields
