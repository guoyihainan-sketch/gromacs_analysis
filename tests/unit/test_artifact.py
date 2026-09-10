"""Artifact/ArtifactStore seam: the public interface skills and the run
directory writer both go through -- see ticket 04.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from gmx_agent.core.artifact import (
    Artifact,
    ArtifactStore,
    contained_artifact_path,
    write_csv_artifact,
    write_figure_artifact,
    write_json_artifact,
)
from gmx_agent.core.errors import InternalError


def _artifact(kind: str = "timeseries", producer: str = "rmsd") -> Artifact:
    return Artifact(
        kind=kind,
        path=Path(f"artifacts/{producer}/{kind}.json"),
        producer=producer,
        units="nm",
        meta={},
        fingerprint="deadbeef",
    )


def test_get_returns_the_single_artifact_of_a_kind() -> None:
    store = ArtifactStore()
    artifact = _artifact()
    store.add(artifact)

    assert store.get("timeseries") is artifact


def test_get_unknown_kind_raises_internal_error() -> None:
    store = ArtifactStore()

    with pytest.raises(InternalError):
        store.get("timeseries")


def test_get_same_kind_two_producers_without_producer_raises_internal_error() -> None:
    store = ArtifactStore()
    store.add(_artifact(producer="rmsd"))
    store.add(_artifact(producer="rmsf"))

    with pytest.raises(InternalError):
        store.get("timeseries")


def test_get_same_kind_two_producers_with_producer_disambiguates() -> None:
    store = ArtifactStore()
    rmsd_artifact = _artifact(producer="rmsd")
    rmsf_artifact = _artifact(producer="rmsf")
    store.add(rmsd_artifact)
    store.add(rmsf_artifact)

    assert store.get("timeseries", producer="rmsf") is rmsf_artifact


def test_get_with_producer_that_produced_nothing_of_that_kind_raises_internal_error() -> None:
    store = ArtifactStore()
    store.add(_artifact(producer="rmsd"))

    with pytest.raises(InternalError):
        store.get("timeseries", producer="rmsf")


def test_get_same_producer_two_artifacts_of_same_kind_names_paths_not_producer() -> None:
    # One producer emitting two artifacts of the same kind (e.g. a future
    # radius-of-gyration skill's time series plot and distribution histogram,
    # both kind "plot") can't be disambiguated by producer name -- naming
    # producers again would be useless since they're identical here.
    store = ArtifactStore()
    first = Artifact(
        kind="plot",
        path=Path("artifacts/rog/timeseries.png"),
        producer="rog",
        units=None,
        meta={},
        fingerprint="aaaa",
    )
    second = Artifact(
        kind="plot",
        path=Path("artifacts/rog/histogram.png"),
        producer="rog",
        units=None,
        meta={},
        fingerprint="bbbb",
    )
    store.add(first)
    store.add(second)

    with pytest.raises(InternalError) as exc_info:
        store.get("plot", producer="rog")

    message = str(exc_info.value)
    assert "artifacts/rog/timeseries.png" in message
    assert "artifacts/rog/histogram.png" in message


def test_write_json_artifact_writes_file_relative_to_run_dir_and_returns_artifact(
    tmp_path: Path,
) -> None:
    artifact = write_json_artifact(
        tmp_path,
        kind="timeseries",
        producer="rmsd",
        relative_path=Path("artifacts/rmsd/rmsd_timeseries.json"),
        payload={"rmsd_nm": [0.0, 0.1]},
        units="nm",
        meta={"n_frames": 2},
    )

    written = tmp_path / "artifacts" / "rmsd" / "rmsd_timeseries.json"
    assert written.exists()
    assert json.loads(written.read_text()) == {"rmsd_nm": [0.0, 0.1]}

    assert artifact.kind == "timeseries"
    assert artifact.path == Path("artifacts/rmsd/rmsd_timeseries.json")
    assert artifact.producer == "rmsd"
    assert artifact.units == "nm"
    assert artifact.meta == {"n_frames": 2}


def test_write_json_artifact_fingerprint_is_sha256_of_the_file_content(tmp_path: Path) -> None:
    import hashlib

    artifact = write_json_artifact(
        tmp_path,
        kind="timeseries",
        producer="rmsd",
        relative_path=Path("artifacts/rmsd/rmsd_timeseries.json"),
        payload={"rmsd_nm": [0.0]},
    )

    written = tmp_path / "artifacts" / "rmsd" / "rmsd_timeseries.json"
    expected = hashlib.sha256(written.read_bytes()).hexdigest()
    assert artifact.fingerprint == expected


def test_write_json_artifact_changes_fingerprint_when_content_changes(tmp_path: Path) -> None:
    first = write_json_artifact(
        tmp_path,
        kind="timeseries",
        producer="rmsd",
        relative_path=Path("a.json"),
        payload={"v": [1]},
    )
    second = write_json_artifact(
        tmp_path,
        kind="timeseries",
        producer="rmsd",
        relative_path=Path("b.json"),
        payload={"v": [2]},
    )

    assert first.fingerprint != second.fingerprint


def test_write_csv_artifact_writes_header_and_rows(tmp_path: Path) -> None:
    artifact = write_csv_artifact(
        tmp_path,
        kind="table",
        producer="rmsd",
        relative_path=Path("artifacts/rmsd/rmsd_timeseries.csv"),
        header=["frame_index", "rmsd_nm"],
        rows=[[0, 0.1], [1, 0.2]],
        units="nm",
    )

    written = tmp_path / "artifacts" / "rmsd" / "rmsd_timeseries.csv"
    text = written.read_text()
    assert text.splitlines()[0] == "frame_index,rmsd_nm"
    assert artifact.kind == "table"
    assert artifact.producer == "rmsd"
    assert artifact.units == "nm"


def test_write_csv_artifact_fingerprint_is_sha256_of_file_content(tmp_path: Path) -> None:
    import hashlib

    artifact = write_csv_artifact(
        tmp_path,
        kind="table",
        producer="rmsd",
        relative_path=Path("table.csv"),
        header=["frame_index", "rmsd_nm"],
        rows=[[0, 1.0]],
    )
    written = tmp_path / "table.csv"
    expected = hashlib.sha256(written.read_bytes()).hexdigest()
    assert artifact.fingerprint == expected


def test_write_figure_artifact_writes_png_and_closes_figure(tmp_path: Path) -> None:
    import hashlib

    import matplotlib.pyplot as plt

    from gmx_agent.core.plotting import plot_hbond_timeseries

    figure = plot_hbond_timeseries([1, 2, 3])
    artifact = write_figure_artifact(
        tmp_path,
        kind="plot",
        producer="hbond",
        relative_path=Path("artifacts/hbond/plot.png"),
        figure=figure,
    )
    written = tmp_path / "artifacts" / "hbond" / "plot.png"
    assert written.exists()
    assert written.stat().st_size > 0
    expected = hashlib.sha256(written.read_bytes()).hexdigest()
    assert artifact.fingerprint == expected
    assert plt.fignum_exists(figure.number) is False


def test_contained_artifact_path_keeps_relative_file_inside_run_dir(tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    run_dir.mkdir()

    resolved = contained_artifact_path(run_dir, Path("artifacts/rmsd/rmsd.json"))

    assert resolved == run_dir / "artifacts" / "rmsd" / "rmsd.json"


def test_contained_artifact_path_rejects_absolute_path(tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    run_dir.mkdir()

    assert contained_artifact_path(run_dir, tmp_path / "evil") is None


def test_contained_artifact_path_rejects_parent_escape(tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    run_dir.mkdir()

    assert contained_artifact_path(run_dir, Path("../../outside")) is None


def test_contained_artifact_path_allows_dotdot_that_stays_inside(tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    run_dir.mkdir()

    resolved = contained_artifact_path(run_dir, Path("artifacts/rmsd/../rmsd/rmsd.json"))

    assert resolved == run_dir / "artifacts" / "rmsd" / "rmsd.json"


def test_contained_artifact_path_rejects_dot_only_and_self_canceling_relative(
    tmp_path: Path,
) -> None:
    run_dir = tmp_path / "run"
    run_dir.mkdir()

    assert contained_artifact_path(run_dir, Path(".")) is None
    assert contained_artifact_path(run_dir, Path("artifacts/..")) is None
