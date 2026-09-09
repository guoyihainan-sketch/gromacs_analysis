"""Step-fingerprint seam: cache invalidation identity (FR-ART-3).

`Artifact.fingerprint` is the sha256 of an artifact file's own bytes.
The step fingerprint hashed here is a different value -- input identity +
serialized params + skill.version + backend.name -- and lives on the
trace step, never on Artifact.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from pydantic import BaseModel

from gmx_agent.core.artifact import InputFile, describe_input_file
from gmx_agent.core.fingerprint import (
    HASH_MODE_CONTENT,
    HASH_MODE_IDENTITY,
    compute_step_fingerprint,
)


class _Params(BaseModel):
    selection: str = "protein and name CA"
    demo: bool = False


def _write(path: Path, content: bytes) -> None:
    path.write_bytes(content)


def test_describe_input_file_default_is_path_size_mtime(tmp_path: Path) -> None:
    path = tmp_path / "traj.dcd"
    _write(path, b"abc")

    described = describe_input_file(path)

    assert described.path == path.resolve()
    assert described.size_bytes == 3
    assert described.mtime_ns == path.stat().st_mtime_ns
    assert described.content_sha256 is None


def test_strict_hash_does_not_call_read_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "traj.dcd"
    content = b"chunked-hash-payload"
    _write(path, content)
    calls: list[Path] = []
    original = Path.read_bytes

    def _spy(self: Path) -> bytes:
        calls.append(self)
        return original(self)

    monkeypatch.setattr(Path, "read_bytes", _spy)
    described = describe_input_file(path, strict_hash=True)
    assert described.content_sha256 == hashlib.sha256(content).hexdigest()
    assert calls == []


def test_describe_input_file_strict_hash_fills_content_sha256(tmp_path: Path) -> None:
    path = tmp_path / "traj.dcd"
    content = b"abc"
    _write(path, content)

    described = describe_input_file(path, strict_hash=True)

    assert described.path == path.resolve()
    assert described.size_bytes == 3
    assert described.content_sha256 == hashlib.sha256(content).hexdigest()


def test_fingerprint_is_stable_when_all_four_inputs_are_unchanged(tmp_path: Path) -> None:
    path = tmp_path / "traj.dcd"
    _write(path, b"abc")
    inputs = [describe_input_file(path)]
    params = _Params()

    first = compute_step_fingerprint(
        input_files=inputs,
        params=params,
        skill_version="1",
        backend_name="mdanalysis",
    )
    second = compute_step_fingerprint(
        input_files=inputs,
        params=params,
        skill_version="1",
        backend_name="mdanalysis",
    )

    assert first == second
    assert len(first) == 64


def test_fingerprint_changes_when_input_file_identity_changes(tmp_path: Path) -> None:
    path = tmp_path / "traj.dcd"
    _write(path, b"abc")
    original = describe_input_file(path)
    changed = InputFile(
        path=original.path,
        size_bytes=original.size_bytes + 1,
        mtime_ns=original.mtime_ns,
    )
    params = _Params()
    kwargs = {"params": params, "skill_version": "1", "backend_name": "mdanalysis"}

    assert compute_step_fingerprint(input_files=[original], **kwargs) != compute_step_fingerprint(
        input_files=[changed], **kwargs
    )


def test_fingerprint_changes_when_params_change(tmp_path: Path) -> None:
    path = tmp_path / "traj.dcd"
    _write(path, b"abc")
    inputs = [describe_input_file(path)]

    assert compute_step_fingerprint(
        input_files=inputs,
        params=_Params(selection="protein and name CA"),
        skill_version="1",
        backend_name="mdanalysis",
    ) != compute_step_fingerprint(
        input_files=inputs,
        params=_Params(selection="backbone"),
        skill_version="1",
        backend_name="mdanalysis",
    )


def test_fingerprint_changes_when_skill_version_changes(tmp_path: Path) -> None:
    path = tmp_path / "traj.dcd"
    _write(path, b"abc")
    inputs = [describe_input_file(path)]
    params = _Params()

    assert compute_step_fingerprint(
        input_files=inputs,
        params=params,
        skill_version="1",
        backend_name="mdanalysis",
    ) != compute_step_fingerprint(
        input_files=inputs,
        params=params,
        skill_version="2",
        backend_name="mdanalysis",
    )


def test_fingerprint_changes_when_backend_name_changes(tmp_path: Path) -> None:
    path = tmp_path / "traj.dcd"
    _write(path, b"abc")
    inputs = [describe_input_file(path)]
    params = _Params()

    assert compute_step_fingerprint(
        input_files=inputs,
        params=params,
        skill_version="1",
        backend_name="mdanalysis",
    ) != compute_step_fingerprint(
        input_files=inputs,
        params=params,
        skill_version="1",
        backend_name="gromacs",
    )


def test_strict_mode_fingerprint_differs_from_default_for_the_same_file(tmp_path: Path) -> None:
    path = tmp_path / "traj.dcd"
    _write(path, b"abc")
    params = _Params()

    default = compute_step_fingerprint(
        input_files=[describe_input_file(path)],
        params=params,
        skill_version="1",
        backend_name="mdanalysis",
        hash_mode=HASH_MODE_IDENTITY,
    )
    strict = compute_step_fingerprint(
        input_files=[describe_input_file(path, strict_hash=True)],
        params=params,
        skill_version="1",
        backend_name="mdanalysis",
        hash_mode=HASH_MODE_CONTENT,
    )

    assert default != strict


def test_strict_mode_fingerprint_ignores_mtime_when_content_is_unchanged(tmp_path: Path) -> None:
    path = tmp_path / "traj.dcd"
    _write(path, b"abc")
    first = describe_input_file(path, strict_hash=True)
    path.touch()
    second = describe_input_file(path, strict_hash=True)
    assert first.mtime_ns != second.mtime_ns
    params = _Params()
    kwargs = {
        "params": params,
        "skill_version": "1",
        "backend_name": "mdanalysis",
        "hash_mode": HASH_MODE_CONTENT,
    }

    assert compute_step_fingerprint(input_files=[first], **kwargs) == compute_step_fingerprint(
        input_files=[second], **kwargs
    )


def test_fingerprint_changes_when_upstream_fingerprint_changes(tmp_path: Path) -> None:
    """A downstream step's own inputs/params/version/backend can stay fixed
    while an upstream dependency's fingerprint changes (its inputs or params
    changed). The downstream fingerprint must fold that in, or `--resume`
    would keep serving stale downstream results computed from the old
    upstream output (the `fel`/`pca` false-cache-hit bug).
    """
    path = tmp_path / "traj.dcd"
    _write(path, b"abc")
    inputs = [describe_input_file(path)]
    params = _Params()
    kwargs = {
        "input_files": inputs,
        "params": params,
        "skill_version": "1",
        "backend_name": "mdanalysis",
    }

    without_upstream = compute_step_fingerprint(**kwargs)
    with_upstream_a = compute_step_fingerprint(**kwargs, upstream_fingerprints={"pca": "aaa"})
    with_upstream_b = compute_step_fingerprint(**kwargs, upstream_fingerprints={"pca": "bbb"})

    assert with_upstream_a != without_upstream
    assert with_upstream_a != with_upstream_b


def test_fingerprint_empty_upstream_fingerprints_matches_absent(tmp_path: Path) -> None:
    path = tmp_path / "traj.dcd"
    _write(path, b"abc")
    inputs = [describe_input_file(path)]
    params = _Params()
    kwargs = {
        "input_files": inputs,
        "params": params,
        "skill_version": "1",
        "backend_name": "mdanalysis",
    }

    assert compute_step_fingerprint(**kwargs) == compute_step_fingerprint(
        **kwargs, upstream_fingerprints={}
    )


def test_fingerprint_payload_is_canonical_json_sha256(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "traj.dcd"
    _write(path, b"abc")
    described = describe_input_file(path)
    params = _Params(demo=True)
    runtime_versions = {
        "tool_version": "0.1.0",
        "MDAnalysis": "2.10.0",
        "GROMACS": None,
    }
    monkeypatch.setattr(
        "gmx_agent.core.fingerprint.fingerprint_runtime_versions",
        lambda: runtime_versions,
    )
    payload = {
        "backend": "mdanalysis",
        "hash_mode": HASH_MODE_IDENTITY,
        "inputs": [
            {
                "mtime_ns": described.mtime_ns,
                "path": str(described.path),
                "size_bytes": described.size_bytes,
            }
        ],
        "params": params.model_dump(mode="json"),
        "runtime_versions": runtime_versions,
        "skill_version": "1",
    }
    expected = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()

    assert (
        compute_step_fingerprint(
            input_files=[described],
            params=params,
            skill_version="1",
            backend_name="mdanalysis",
        )
        == expected
    )


def test_same_size_preserved_mtime_different_bytes_changes_trajectory_fingerprint(
    tmp_path: Path,
) -> None:
    """cp -p of a same-size topology/trajectory must invalidate the step fingerprint."""
    import os

    from gmx_agent.core.fingerprint import fingerprint_for_skill_step
    from gmx_agent.skills.rmsd.skill import RmsdParams, RmsdSkill

    topology = tmp_path / "top.psf"
    trajectory = tmp_path / "traj.dcd"
    topology.write_bytes(b"TOPOLOGY")
    original = b"TRAJDATA"
    trajectory.write_bytes(original)
    params = RmsdParams(topology=topology, trajectory=trajectory)
    first, _ = fingerprint_for_skill_step(RmsdSkill, params, backend_name="mdanalysis")

    replacement = b"TRAJXXXX"
    assert len(replacement) == len(original)
    assert replacement != original
    mtime_ns = trajectory.stat().st_mtime_ns
    atime_ns = trajectory.stat().st_atime_ns
    trajectory.write_bytes(replacement)
    os.utime(trajectory, ns=(atime_ns, mtime_ns))
    assert trajectory.stat().st_size == len(original)
    assert trajectory.stat().st_mtime_ns == mtime_ns

    second, _ = fingerprint_for_skill_step(RmsdSkill, params, backend_name="mdanalysis")
    assert first != second


def test_fingerprint_changes_when_tool_or_library_versions_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Upgrading the package or MDAnalysis/GROMACS must invalidate --resume."""
    path = tmp_path / "traj.dcd"
    _write(path, b"abc")
    inputs = [describe_input_file(path)]
    kwargs = {
        "input_files": inputs,
        "params": _Params(),
        "skill_version": "1",
        "backend_name": "mdanalysis",
    }
    baseline = {
        "tool_version": "0.1.0",
        "MDAnalysis": "2.10.0",
        "GROMACS": None,
    }

    def _versions(**overrides: object) -> dict[str, object]:
        payload: dict[str, object] = dict(baseline)
        payload.update(overrides)
        return payload

    monkeypatch.setattr(
        "gmx_agent.core.fingerprint.fingerprint_runtime_versions",
        lambda: _versions(),
        raising=False,
    )
    original = compute_step_fingerprint(**kwargs)

    monkeypatch.setattr(
        "gmx_agent.core.fingerprint.fingerprint_runtime_versions",
        lambda: _versions(tool_version="0.2.0"),
        raising=False,
    )
    assert compute_step_fingerprint(**kwargs) != original

    monkeypatch.setattr(
        "gmx_agent.core.fingerprint.fingerprint_runtime_versions",
        lambda: _versions(MDAnalysis="2.11.0"),
        raising=False,
    )
    assert compute_step_fingerprint(**kwargs) != original

    monkeypatch.setattr(
        "gmx_agent.core.fingerprint.fingerprint_runtime_versions",
        lambda: _versions(GROMACS="2024.2"),
        raising=False,
    )
    assert compute_step_fingerprint(**kwargs) != original
