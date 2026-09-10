"""Unit tests for `core.session.ChatSession` (ticket 24)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from gmx_agent.core.artifact import Artifact, InputFile
from gmx_agent.core.session import ChatSession


def test_recent_messages_bounded_to_max_recent_messages() -> None:
    session = ChatSession(max_recent_messages=3)

    for index in range(7):
        session.record_message("user", f"message {index}")

    assert len(session.recent_messages) == 3
    assert [m.text for m in session.recent_messages] == ["message 4", "message 5", "message 6"]


def test_default_max_recent_messages_is_five() -> None:
    session = ChatSession()

    for index in range(10):
        session.record_message("user", str(index))

    assert len(session.recent_messages) == 5


def test_to_prompt_context_reports_current_trajectory_and_topology() -> None:
    session = ChatSession()
    session.update_inputs(trajectory=Path("data/traj.dcd"), topology=Path("data/topo.psf"))

    context = session.to_prompt_context()

    assert "data/traj.dcd" in context
    assert "data/topo.psf" in context


def test_to_prompt_context_reports_completed_capabilities_and_artifacts() -> None:
    session = ChatSession()
    session.record_capability("rmsd")
    session.artifacts.append(
        Artifact(
            kind="timeseries",
            path=Path("artifacts/rmsd/rmsd_timeseries.json"),
            producer="rmsd",
            units="nm",
            meta={},
            fingerprint="abc123",
        )
    )
    session.run_dir = Path("runs/20260101T000000Z-deadbeef")

    context = session.to_prompt_context()

    assert "rmsd" in context
    assert "artifacts/rmsd/rmsd_timeseries.json" in context
    assert "runs/20260101T000000Z-deadbeef" in context


def test_to_prompt_context_before_any_analysis_reports_unset_state() -> None:
    session = ChatSession()

    context = session.to_prompt_context()

    assert "none set yet" in context
    assert "none yet" in context
    assert "not created yet" in context


def test_save_and_load_round_trip_preserves_state(tmp_path: Path) -> None:
    session = ChatSession(max_recent_messages=2)
    session.update_inputs(trajectory=Path("data/traj.dcd"), topology=Path("data/topo.psf"))
    session.record_capability("rmsd")
    session.record_message("user", "first")
    session.record_message("assistant", "second")
    session.record_message("user", "third")
    session.artifacts.append(
        Artifact(
            kind="timeseries",
            path=Path("artifacts/rmsd/rmsd_timeseries.json"),
            producer="rmsd",
            units="nm",
            meta={"n_frames": 98},
            fingerprint="abc123",
        )
    )
    session.input_files.append(InputFile(path=Path("data/topo.psf"), size_bytes=10, mtime_ns=123))
    session.run_dir = tmp_path / "run"
    session.created_at = "2026-01-01T00:00:00+00:00"

    path = tmp_path / "session.json"
    session.save(path)
    loaded = ChatSession.load(path)

    assert loaded.trajectory == session.trajectory
    assert loaded.topology == session.topology
    assert loaded.completed_capabilities == ["rmsd"]
    assert loaded.run_dir == session.run_dir
    assert loaded.created_at == session.created_at
    assert len(loaded.artifacts) == 1
    assert loaded.artifacts[0].fingerprint == "abc123"
    assert len(loaded.input_files) == 1
    assert loaded.input_files[0].size_bytes == 10
    # Bounded window survives the round trip, including the bound itself.
    assert loaded.max_recent_messages == 2
    assert [m.text for m in loaded.recent_messages] == ["second", "third"]


def test_save_writes_valid_json(tmp_path: Path) -> None:
    session = ChatSession()
    path = tmp_path / "session.json"

    session.save(path)

    payload = json.loads(path.read_text())
    assert payload["trajectory"] is None
    assert payload["completed_capabilities"] == []


def test_save_does_not_leave_partial_file_on_mid_write_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = ChatSession()
    path = tmp_path / "session.json"
    original = Path.write_text

    def write_half_then_fail(
        self: Path,
        data: str,
        encoding: str | None = None,
        errors: str | None = None,
        newline: str | None = None,
    ) -> int:
        original(
            self, data[: max(1, len(data) // 2)], encoding=encoding, errors=errors, newline=newline
        )
        raise OSError("simulated mid-write failure")

    monkeypatch.setattr(Path, "write_text", write_half_then_fail)

    with pytest.raises(OSError, match="simulated mid-write failure"):
        session.save(path)

    assert not path.exists()
