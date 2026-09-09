"""Step fingerprint: the cache-invalidation hash stored on a trace step.

This is not `Artifact.fingerprint` (sha256 of an artifact file's own
bytes). A step fingerprint is:

    sha256(input file identity + serialized params + skill.version + backend.name
    + tool_version + MDAnalysis/GROMACS versions)

Default input identity is `InputFile`'s `(path, size_bytes, mtime_ns)`
triple. Topology and trajectory files also fold in `content_sha256` even
without `--strict-hash`, so a same-size `cp -p` replacement cannot reuse a
cached step. `--strict-hash` switches every input to `(path, content_sha256)`
and a different `hash_mode` tag so the two modes can never reuse each
other's cache entries (FR-ART-3).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import BaseModel

from gmx_agent.core.artifact import InputFile
from gmx_agent.core.skill import Skill
from gmx_agent.core.version import tool_version

HASH_MODE_IDENTITY = "identity"
HASH_MODE_CONTENT = "content"


def fingerprint_runtime_versions() -> dict[str, str | None]:
    """Package and backend-library versions folded into the step fingerprint."""
    import MDAnalysis

    from gmx_agent.backends.gmx_subprocess import gmx_version

    return {
        "tool_version": tool_version(),
        "MDAnalysis": str(MDAnalysis.__version__),
        "GROMACS": gmx_version(),
    }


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
    payload: dict[str, object] = {
        "mtime_ns": input_file.mtime_ns,
        "path": path,
        "size_bytes": input_file.size_bytes,
    }
    if input_file.content_sha256 is not None:
        payload["content_sha256"] = input_file.content_sha256
    return payload


def _fingerprint_payload(
    *,
    input_files: Sequence[InputFile],
    params: BaseModel | Mapping[str, Any],
    skill_version: str,
    backend_name: str,
    hash_mode: str = HASH_MODE_IDENTITY,
    upstream_fingerprints: Mapping[str, str] | None = None,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "backend": backend_name,
        "hash_mode": hash_mode,
        "inputs": [_serialize_input(f, hash_mode) for f in input_files],
        "params": _dump_params(params),
        "runtime_versions": fingerprint_runtime_versions(),
        "skill_version": skill_version,
    }
    # Only present when non-empty, so a step with no `requires` (the common
    # case) keeps its pre-existing fingerprint/cache-key shape. A step that
    # does depend on others (see `Skill.requires`) must fold each upstream
    # step's own fingerprint in here -- otherwise its cache key never
    # changes when the upstream *output* changes without its own
    # inputs/params changing, and `--resume` serves stale downstream
    # results computed from an old upstream run (the `fel`/`pca` bug).
    if upstream_fingerprints:
        payload["upstream_fingerprints"] = dict(sorted(upstream_fingerprints.items()))
    return payload


def compute_step_fingerprint(
    *,
    input_files: Sequence[InputFile],
    params: BaseModel | Mapping[str, Any],
    skill_version: str,
    backend_name: str,
    hash_mode: str = HASH_MODE_IDENTITY,
    upstream_fingerprints: Mapping[str, str] | None = None,
) -> str:
    payload = _fingerprint_payload(
        input_files=input_files,
        params=params,
        skill_version=skill_version,
        backend_name=backend_name,
        hash_mode=hash_mode,
        upstream_fingerprints=upstream_fingerprints,
    )
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def fingerprint_for_skill_step(
    skill_cls: type[Skill[Any]],
    params: BaseModel,
    *,
    backend_name: str,
    strict_hash: bool = False,
    upstream_fingerprints: Mapping[str, str] | None = None,
) -> tuple[str, list[InputFile]]:
    """Resolve inputs and compute the step fingerprint for one skill invocation."""
    skill = skill_cls()
    input_files = skill.describe_inputs(params, strict_hash=strict_hash)
    hash_mode = HASH_MODE_CONTENT if strict_hash else HASH_MODE_IDENTITY
    deps: dict[str, str] | None = None
    if upstream_fingerprints:
        filtered = {
            dep: upstream_fingerprints[dep]
            for dep in skill_cls.requires
            if dep in upstream_fingerprints
        }
        if filtered:
            deps = filtered
    fingerprint = compute_step_fingerprint(
        input_files=input_files,
        params=params,
        skill_version=skill_cls.version,
        backend_name=backend_name,
        hash_mode=hash_mode,
        upstream_fingerprints=deps,
    )
    return fingerprint, input_files


__all__ = [
    "HASH_MODE_CONTENT",
    "HASH_MODE_IDENTITY",
    "compute_step_fingerprint",
    "fingerprint_for_skill_step",
    "fingerprint_runtime_versions",
]
