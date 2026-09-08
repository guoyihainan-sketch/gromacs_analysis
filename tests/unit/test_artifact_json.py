"""Shared Artifact/InputFile JSON codecs must accept a missing fingerprint."""

from pathlib import Path

from gmx_agent.core.artifact import Artifact, artifact_from_json, artifact_to_json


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
