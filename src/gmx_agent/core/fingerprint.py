"""Step fingerprint: the cache-invalidation hash stored on a trace step.

This is not `Artifact.fingerprint` (sha256 of an artifact file's own
bytes). A step fingerprint is:

    sha256(input file identity + serialized params + skill.version + backend.name)

Default input identity is `InputFile`'s `(path, size_bytes, mtime_ns)`
triple. `--strict-hash` switches to `(path, content_sha256)` and a
different `hash_mode` tag so the two modes can never reuse each other's
cache entries (FR-ART-3).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import BaseModel

from gmx_agent.core.artifact import InputFile

HASH_MODE_IDENTITY = "identity"
HASH_MODE_CONTENT = "content"


def _dump_params(params: BaseModel | Mapping[str, Any]) -> dict[str, Any]:
    if isinstance(params, BaseModel):
        dumped = params.model_dump(mode="json")
        if not isinstance(dumped, dict):
            return {"value": dumped}
        return dumped
    return dict(params)


def _serialize_input(input_file: InputFile, hash_mode: str) -> dict[str, object]:
    path = str(input_file.path)
    if hash_mode == HASH_MODE_CONTENT:
        return {"content_sha256": input_file.content_sha256, "path": path}
    return {
        "mtime_ns": input_file.mtime_ns,
        "path": path,
        "size_bytes": input_file.size_bytes,
    }


def fingerprint_payload(
    *,
    input_files: Sequence[InputFile],
    params: BaseModel | Mapping[str, Any],
    skill_version: str,
    backend_name: str,
    hash_mode: str = HASH_MODE_IDENTITY,
) -> dict[str, object]:
    return {
        "backend": backend_name,
        "hash_mode": hash_mode,
        "inputs": [_serialize_input(f, hash_mode) for f in input_files],
        "params": _dump_params(params),
        "skill_version": skill_version,
    }


def compute_step_fingerprint(
    *,
    input_files: Sequence[InputFile],
    params: BaseModel | Mapping[str, Any],
    skill_version: str,
    backend_name: str,
    hash_mode: str = HASH_MODE_IDENTITY,
) -> str:
    payload = fingerprint_payload(
        input_files=input_files,
        params=params,
        skill_version=skill_version,
        backend_name=backend_name,
        hash_mode=hash_mode,
    )
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


__all__ = [
    "HASH_MODE_CONTENT",
    "HASH_MODE_IDENTITY",
    "compute_step_fingerprint",
    "fingerprint_payload",
]
