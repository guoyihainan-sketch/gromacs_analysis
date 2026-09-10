"""Shared Artifact/InputFile JSON codecs must accept a missing fingerprint."""

from pathlib import Path

from gmx_agent.core.artifact import (
    Artifact,
    artifact_from_json,
    artifact_to_json,
    contained_artifact_path,
)


def test_artifact_from_json_accepts_missing_fingerprint() -> None:
    artifact = artifact_from_json(
        {
            "kind": "timeseries",
            "path": "artifacts/rmsd/rmsd.json",
            "producer": "rmsd",
            "units": "nm",
            "meta": {},
        }
    )
    assert artifact.fingerprint == ""
    assert artifact_to_json(artifact)["fingerprint"] == ""


def test_artifact_round_trip_preserves_fields() -> None:
    original = Artifact(
        kind="table",
        path=Path("artifacts/rmsd/rmsd.csv"),
        producer="rmsd",
        units="nm",
        meta={"n": 1},
        fingerprint="abc",
    )
    rebuilt = artifact_from_json(artifact_to_json(original))
    assert rebuilt == original


def test_artifact_from_json_absolute_path_is_not_inside_run_dir(tmp_path: Path) -> None:
    artifact = artifact_from_json(
        {
            "kind": "timeseries",
            "path": str(tmp_path / "evil"),
            "producer": "rmsd",
            "units": "nm",
            "meta": {},
            "fingerprint": "abc",
        }
    )

    assert contained_artifact_path(tmp_path / "run", artifact.path) is None


def test_artifact_from_json_parent_escape_is_not_inside_run_dir(tmp_path: Path) -> None:
    artifact = artifact_from_json(
        {
            "kind": "timeseries",
            "path": "../../outside",
            "producer": "rmsd",
            "units": "nm",
            "meta": {},
            "fingerprint": "abc",
        }
    )

    assert contained_artifact_path(tmp_path / "run", artifact.path) is None
