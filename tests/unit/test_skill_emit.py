"""Public emit helpers: one artifact kind each, and a failed plot leaves nothing."""

from pathlib import Path

import pytest
from matplotlib.figure import Figure

from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend
from gmx_agent.config.settings import Settings
from gmx_agent.core.artifact import ArtifactStore
from gmx_agent.core.skill import SkillContext
from gmx_agent.skills.hbond.skill import HbondParams, HbondSkill
from gmx_agent.skills.rmsd.skill import RmsdParams, RmsdSkill


def _ctx(tmp_path: Path) -> SkillContext:
    return SkillContext(
        backend=MDAnalysisBackend(),
        settings=Settings(),
        trace_id="test-trace",
        run_dir=tmp_path,
        artifacts=ArtifactStore(),
    )


def _files(tmp_path: Path) -> list[Path]:
    return sorted(path for path in tmp_path.rglob("*") if path.is_file())


def test_emit_json_writes_only_the_named_json(tmp_path: Path) -> None:
    artifact = RmsdSkill().emit_json(
        _ctx(tmp_path),
        payload={"rmsd_nm": [0.1]},
        filename="rmsd_timeseries.json",
        kind="timeseries",
        units="nm",
        meta={"n_frames": 1},
    )

    written = tmp_path / "artifacts" / "rmsd" / "rmsd_timeseries.json"
    assert artifact.path == Path("artifacts/rmsd/rmsd_timeseries.json")
    assert artifact.kind == "timeseries"
    assert artifact.producer == "rmsd"
    assert artifact.units == "nm"
    assert artifact.meta == {"n_frames": 1}
    assert written.read_text(encoding="utf-8") == ('{\n  "rmsd_nm": [\n    0.1\n  ]\n}')
    assert _files(tmp_path) == [written]


def test_emit_table_writes_only_the_named_csv(tmp_path: Path) -> None:
    artifact = RmsdSkill().emit_table(
        _ctx(tmp_path),
        header=["frame_index", "rmsd_nm"],
        rows=[[0, 0.1]],
        filename="rmsd_timeseries.csv",
        units="nm",
        meta={"n_frames": 1},
    )

    written = tmp_path / "artifacts" / "rmsd" / "rmsd_timeseries.csv"
    assert artifact.path == Path("artifacts/rmsd/rmsd_timeseries.csv")
    assert artifact.kind == "table"
    assert artifact.producer == "rmsd"
    assert artifact.units == "nm"
    assert artifact.meta == {"n_frames": 1}
    assert written.read_text(encoding="utf-8").splitlines() == [
        "frame_index,rmsd_nm",
        "0,0.1",
    ]
    assert _files(tmp_path) == [written]


def test_emit_plot_writes_only_the_named_png(tmp_path: Path) -> None:
    figure = Figure()
    figure.add_subplot().plot([0.0, 1.0], [0.0, 0.1])

    artifact = RmsdSkill().emit_plot(
        _ctx(tmp_path),
        figure=figure,
        filename="rmsd_timeseries.png",
        meta={"n_frames": 1, "converged": False},
    )

    written = tmp_path / "artifacts" / "rmsd" / "rmsd_timeseries.png"
    assert artifact.path == Path("artifacts/rmsd/rmsd_timeseries.png")
    assert artifact.kind == "plot"
    assert artifact.producer == "rmsd"
    assert artifact.units is None
    assert artifact.meta == {"n_frames": 1, "converged": False}
    assert written.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    assert _files(tmp_path) == [written]


def test_plot_failure_before_emit_leaves_no_json_csv_or_png(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*_args: object, **_kwargs: object) -> object:
        raise RuntimeError("matplotlib failed")

    monkeypatch.setattr("gmx_agent.skills.rmsd.skill.plot_rmsd_timeseries", boom)

    with pytest.raises(RuntimeError, match="matplotlib failed"):
        RmsdSkill().run(_ctx(tmp_path), RmsdParams(demo=True))

    leftover = _files(tmp_path)
    assert leftover == []


def test_hbond_artifact_order_is_timeseries_pair_rankings_table_plot(
    tmp_path: Path,
) -> None:
    result = HbondSkill().run(_ctx(tmp_path), HbondParams(demo=True))
    assert [artifact.kind for artifact in result.artifacts] == [
        "timeseries",
        "pair_rankings",
        "table",
        "plot",
    ]
    assert [artifact.path.name for artifact in result.artifacts] == [
        "hbond_timeseries.json",
        "hbond_pair_rankings.json",
        "hbond_timeseries.csv",
        "hbond_timeseries.png",
    ]
