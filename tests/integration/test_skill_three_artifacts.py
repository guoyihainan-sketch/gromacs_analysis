"""Integration: each analysis skill writes table, JSON result, and plot (ticket 18)."""

from __future__ import annotations

import csv
from pathlib import Path

import pytest
from typer.testing import CliRunner

from gmx_agent.cli.main import app

pytest.importorskip("MDAnalysisTests")

runner = CliRunner()

_SKILLS = ("rmsd", "rmsf", "hbond", "gyrate", "pca", "fel")


@pytest.fixture(autouse=True)
def _run_root_under_tmp_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GMXA_RUN_ROOT", str(tmp_path / "runs"))


def _single_run_directory(run_root: Path) -> Path:
    children = [path for path in run_root.iterdir() if path.is_dir()]
    assert len(children) == 1
    return children[0]


def _artifact_paths(run_dir: Path, skill: str) -> list[Path]:
    skill_dir = run_dir / "artifacts" / skill
    assert skill_dir.is_dir(), f"missing artifacts directory for {skill}"
    return sorted(path for path in skill_dir.iterdir() if path.is_file())


@pytest.mark.parametrize("skill", _SKILLS)
def test_demo_run_writes_three_non_empty_artifact_files(tmp_path: Path, skill: str) -> None:
    result = runner.invoke(app, ["run", skill, "--demo"])
    assert result.exit_code == 0, result.output

    run_dir = _single_run_directory(tmp_path / "runs")
    paths = _artifact_paths(run_dir, skill)
    assert len(paths) >= 3, f"{skill}: expected at least 3 files, got {[p.name for p in paths]}"

    csv_files = [path for path in paths if path.suffix == ".csv"]
    json_files = [path for path in paths if path.suffix == ".json"]
    png_files = [path for path in paths if path.suffix == ".png"]
    assert len(csv_files) >= 1
    assert len(json_files) >= 1
    assert len(png_files) >= 1

    for path in paths:
        assert path.stat().st_size > 0, f"{path} is empty"


@pytest.mark.parametrize("skill", ("rmsd", "rmsf", "gyrate", "pca"))
def test_csv_header_columns_include_unit_suffixes(tmp_path: Path, skill: str) -> None:
    result = runner.invoke(app, ["run", skill, "--demo"])
    assert result.exit_code == 0, result.output

    run_dir = _single_run_directory(tmp_path / "runs")
    csv_files = sorted((run_dir / "artifacts" / skill).glob("*.csv"))
    assert csv_files
    with csv_files[0].open(newline="") as handle:
        header = next(csv.reader(handle))
    assert any(column.endswith("_nm") for column in header), header


def test_hbond_csv_header_uses_frame_index_and_hbond_count(tmp_path: Path) -> None:
    result = runner.invoke(app, ["run", "hbond", "--demo"])
    assert result.exit_code == 0, result.output
    run_dir = _single_run_directory(tmp_path / "runs")
    csv_path = run_dir / "artifacts" / "hbond" / "hbond_timeseries.csv"
    with csv_path.open(newline="") as handle:
        header = next(csv.reader(handle))
    assert header == ["frame_index", "hbond_count"]


def test_fel_csv_header_uses_kj_mol_suffix(tmp_path: Path) -> None:
    result = runner.invoke(app, ["run", "fel", "--demo"])
    assert result.exit_code == 0, result.output
    run_dir = _single_run_directory(tmp_path / "runs")
    csv_path = run_dir / "artifacts" / "fel" / "free_energy_grid.csv"
    with csv_path.open(newline="") as handle:
        header = next(csv.reader(handle))
    assert "free_energy_kj_mol" in header
    assert "pc1_nm" in header
    assert "pc2_nm" in header
