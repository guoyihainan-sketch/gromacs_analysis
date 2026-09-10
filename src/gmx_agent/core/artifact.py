"""Artifact: a produced file's disk address plus enough metadata to identify
and diff it, without ever holding the file's data in memory across skills.

`Artifact.fingerprint` is the sha256 of the artifact *file's own content*.
Its only job is letting two run directories be diffed at the artifact level.
It is unrelated to (and must never be confused with) a step
fingerprint -- `sha256(input file identity + params + skill.version +
backend.name)`, used for cache invalidation and stored in the execution
trace, not on `Artifact`. Conflating the two would make the cache think an
artifact changed just because its file was rewritten byte-for-byte (a new
timestamp, different floating-point tail) with no real input change.

`ArtifactStore` is the run-scoped registry a `SkillContext` carries: skills
`add()` what they produce, and any skill (including a later DAG step) can
`get()` an upstream artifact by kind. Two skills may produce the same kind;
`get()` without `producer=` then raises rather than silently picking one.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from matplotlib.figure import Figure

from gmx_agent.core.errors import InternalError

_HASH_CHUNK_BYTES = 1024 * 1024


def contained_artifact_path(run_dir: Path, artifact_path: Path) -> Path | None:
    """Join ``artifact_path`` onto ``run_dir`` when the result stays inside.

    Absolute paths and any ``..`` that would leave ``run_dir`` return
    ``None``. The check is lexical: it does not ``stat`` or hash files
    outside ``run_dir``. Callers that join a recorded artifact path onto
    a run directory (resume reuse, report rendering) must use this helper
    so a tampered ``trace.json`` cannot point at ``/tmp`` or ``../..``.
    """
    if artifact_path.is_absolute():
        return None
    relative_parts: list[str] = []
    for part in artifact_path.parts:
        if part in ("", "."):
            continue
        if part == "..":
            if not relative_parts:
                return None
            relative_parts.pop()
            continue
        relative_parts.append(part)
    if not relative_parts:
        return None
    return run_dir.joinpath(*relative_parts)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(_HASH_CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


@dataclass(frozen=True)
class Artifact:
    kind: str
    path: Path  # relative to the owning run directory
    producer: str  # name of the skill that produced it
    units: str | None
    meta: dict[str, Any]
    fingerprint: str  # sha256 of the artifact file's own content


@dataclass(frozen=True)
class InputFile:
    """Identity of a resolved input file, for the manifest's input snapshot
    and for the step fingerprint's "input file identity" (FR-ART-3).

    Default identity is the `(path, size_bytes, mtime_ns)` triple.
    `--strict-hash` fills `content_sha256` on the same type so both modes
    agree on what "the same input" means -- they do not use a parallel type.
    `path` is absolute: the manifest must let a user locate exactly which
    file on disk a run consumed, regardless of the cwd it was invoked from.
    """

    path: Path
    size_bytes: int
    mtime_ns: int
    content_sha256: str | None = None


def describe_input_file(path: Path, *, strict_hash: bool = False) -> InputFile:
    resolved = path.resolve()
    stat = resolved.stat()
    content_sha256 = sha256_file(resolved) if strict_hash else None
    return InputFile(
        path=resolved,
        size_bytes=stat.st_size,
        mtime_ns=stat.st_mtime_ns,
        content_sha256=content_sha256,
    )


class ArtifactStore:
    """Run-scoped registry of produced artifacts, keyed by kind and producer.

    Only stores `Artifact` records (paths + metadata), never artifact file
    contents -- see FR-ART-1: the run directory on disk is the sole source of
    truth, not an in-memory cache that could disagree with it.
    """

    def __init__(self) -> None:
        self._artifacts: list[Artifact] = []

    def add(self, artifact: Artifact) -> None:
        if artifact in self._artifacts:
            return
        self._artifacts.append(artifact)

    def all(self) -> list[Artifact]:
        return list(self._artifacts)

    def get(self, kind: str, *, producer: str | None = None) -> Artifact:
        matches = [a for a in self._artifacts if a.kind == kind]
        if producer is not None:
            matches = [a for a in matches if a.producer == producer]
            if not matches:
                raise InternalError(f"no artifact of kind '{kind}' from producer '{producer}'")
        elif not matches:
            raise InternalError(f"no artifact of kind '{kind}'")
        # Hoisted so it covers both branches: with `producer` given, every
        # remaining match shares the same producer, so naming producers
        # again would be useless -- name the competing paths instead.
        if len(matches) > 1:
            if producer is not None:
                paths = ", ".join(sorted(str(a.path) for a in matches))
                raise InternalError(
                    f"producer '{producer}' emitted multiple artifacts of kind '{kind}' "
                    f"({paths}); ArtifactStore.get() cannot disambiguate further"
                )
            producers = ", ".join(sorted(a.producer for a in matches))
            raise InternalError(
                f"multiple producers of artifact kind '{kind}' ({producers}); "
                "specify producer= to disambiguate"
            )
        return matches[0]


def _fingerprint_file_bytes(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def write_csv_artifact(
    run_dir: Path,
    *,
    kind: str,
    producer: str,
    relative_path: Path,
    header: Sequence[str],
    rows: Sequence[Sequence[Any]],
    units: str | None = None,
    meta: dict[str, Any] | None = None,
) -> Artifact:
    """Write tabular data as CSV under ``run_dir / relative_path``."""
    full_path = run_dir / relative_path
    full_path.parent.mkdir(parents=True, exist_ok=True)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(header)
    writer.writerows(rows)
    content = buffer.getvalue().encode("utf-8")
    full_path.write_bytes(content)
    return Artifact(
        kind=kind,
        path=relative_path,
        producer=producer,
        units=units,
        meta=meta or {},
        fingerprint=_fingerprint_file_bytes(content),
    )


def write_figure_artifact(
    run_dir: Path,
    *,
    kind: str,
    producer: str,
    relative_path: Path,
    figure: Figure,
    units: str | None = None,
    meta: dict[str, Any] | None = None,
    dpi: int = 150,
) -> Artifact:
    """Persist a matplotlib figure as PNG and return its ``Artifact`` record."""
    import matplotlib.pyplot as plt

    full_path = run_dir / relative_path
    full_path.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(full_path, dpi=dpi, bbox_inches="tight")
    plt.close(figure)
    content = full_path.read_bytes()
    return Artifact(
        kind=kind,
        path=relative_path,
        producer=producer,
        units=units,
        meta=meta or {},
        fingerprint=_fingerprint_file_bytes(content),
    )


def write_json_artifact(
    run_dir: Path,
    *,
    kind: str,
    producer: str,
    relative_path: Path,
    payload: Any,
    units: str | None = None,
    meta: dict[str, Any] | None = None,
) -> Artifact:
    """Write `payload` as JSON under `run_dir / relative_path` and return the
    `Artifact` describing it, fingerprint included. The file is the artifact;
    this is the one place that turns in-memory results into the on-disk
    record `ArtifactStore` and the run directory metadata point at.
    """
    full_path = run_dir / relative_path
    full_path.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(payload, indent=2).encode("utf-8")
    full_path.write_bytes(content)
    fingerprint = _fingerprint_file_bytes(content)
    return Artifact(
        kind=kind,
        path=relative_path,
        producer=producer,
        units=units,
        meta=meta or {},
        fingerprint=fingerprint,
    )


def artifact_to_json(artifact: Artifact) -> dict[str, Any]:
    return {
        "kind": artifact.kind,
        "path": str(artifact.path),
        "producer": artifact.producer,
        "units": artifact.units,
        "meta": artifact.meta,
        "fingerprint": artifact.fingerprint,
    }


def artifact_from_json(raw: dict[str, Any]) -> Artifact:
    return Artifact(
        kind=str(raw["kind"]),
        path=Path(str(raw["path"])),
        producer=str(raw["producer"]),
        units=raw["units"] if raw.get("units") is None else str(raw["units"]),
        meta=dict(raw.get("meta") or {}),
        fingerprint=str(raw.get("fingerprint") or ""),
    )


def input_file_to_json(input_file: InputFile) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "path": str(input_file.path),
        "size_bytes": input_file.size_bytes,
        "mtime_ns": input_file.mtime_ns,
    }
    if input_file.content_sha256 is not None:
        payload["content_sha256"] = input_file.content_sha256
    return payload


def input_file_from_json(raw: dict[str, Any]) -> InputFile:
    return InputFile(
        path=Path(str(raw["path"])),
        size_bytes=int(raw["size_bytes"]),
        mtime_ns=int(raw["mtime_ns"]),
        content_sha256=raw.get("content_sha256"),
    )


def dedupe_input_files(input_files: Sequence[InputFile]) -> list[InputFile]:
    seen: set[str] = set()
    deduped: list[InputFile] = []
    for input_file in input_files:
        key = str(input_file.path)
        if key not in seen:
            seen.add(key)
            deduped.append(input_file)
    return deduped


__all__ = [
    "Artifact",
    "ArtifactStore",
    "InputFile",
    "artifact_from_json",
    "artifact_to_json",
    "contained_artifact_path",
    "dedupe_input_files",
    "describe_input_file",
    "input_file_from_json",
    "input_file_to_json",
    "sha256_file",
    "write_csv_artifact",
    "write_figure_artifact",
    "write_json_artifact",
]
