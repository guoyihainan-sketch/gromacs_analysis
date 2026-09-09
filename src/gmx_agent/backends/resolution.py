"""Backend selection with at-most-one graceful fallback (FR-BE-2/3)."""

from __future__ import annotations

from dataclasses import dataclass

from gmx_agent.backends.base import Backend
from gmx_agent.backends.gmx_backend import GmxBackend
from gmx_agent.backends.gmx_subprocess import probe_gmx_available
from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend
from gmx_agent.backends.registry import resolve_backend
from gmx_agent.config.settings import Settings
from gmx_agent.core.capability import (
    Capability,
    _collect_required_capabilities,
    validate_skill_capabilities,
)
from gmx_agent.core.dag import ExecutionPlan
from gmx_agent.core.errors import BackendError
from gmx_agent.skills.registry import get_skill


@dataclass(frozen=True)
class BackendResolution:
    backend: Backend
    requested: str
    warnings: tuple[str, ...]


def _missing_capabilities(
    backend: Backend, required: frozenset[Capability]
) -> frozenset[Capability]:
    return required - backend.capabilities


def _gmx_unavailable_reason(required: frozenset[Capability]) -> str:
    if not probe_gmx_available():
        return "GROMACS (gmx) is not installed or not on PATH"
    missing = _missing_capabilities(GmxBackend(), required)
    if missing:
        names = ", ".join(sorted(cap.value for cap in missing))
        return f"gmx backend does not implement required capabilities: {names}"
    return "gmx backend unavailable"


def _fallback_warning(requested: str, *, reason: str, target: str) -> str:
    return f"requested backend {requested!r} unavailable ({reason}); fell back to {target!r}"


def resolve_run_backend(
    requested: str,
    *,
    prefer_gmx: bool,
    required_capabilities: frozenset[Capability],
) -> BackendResolution:
    """Pick a backend for a run. Falls back from gmx to mdanalysis at most once."""
    normalized = requested.strip().lower()
    if normalized not in {"auto", "mdanalysis", "gmx"}:
        raise BackendError(f"unknown backend selector {requested!r}")

    mdanalysis = resolve_backend(MDAnalysisBackend.name)
    missing_on_mdanalysis = _missing_capabilities(mdanalysis, required_capabilities)
    if missing_on_mdanalysis:
        names = ", ".join(sorted(cap.value for cap in missing_on_mdanalysis))
        raise BackendError(f"backend 'mdanalysis' does not support required capability: {names}")

    if normalized == "mdanalysis":
        return BackendResolution(backend=mdanalysis, requested=normalized, warnings=())

    wants_gmx = normalized == "gmx" or (normalized == "auto" and prefer_gmx)
    if not wants_gmx:
        return BackendResolution(backend=mdanalysis, requested=normalized, warnings=())

    gmx = resolve_backend(GmxBackend.name)
    if probe_gmx_available() and not _missing_capabilities(gmx, required_capabilities):
        return BackendResolution(backend=gmx, requested=normalized, warnings=())

    reason = _gmx_unavailable_reason(required_capabilities)
    warning = _fallback_warning("gmx", reason=reason, target=mdanalysis.name)
    return BackendResolution(backend=mdanalysis, requested=normalized, warnings=(warning,))


def resolve_backend_for_plan(
    plan: ExecutionPlan,
    settings: Settings,
    backend_choice: str | None = None,
) -> BackendResolution:
    """Resolve the compute backend for an execution plan.

    Collects required capabilities from `plan`, then calls `resolve_run_backend`.
    """
    resolution = resolve_run_backend(
        backend_choice or settings.default_backend,
        prefer_gmx=settings.prefer_gmx,
        required_capabilities=_collect_required_capabilities(plan),
    )
    for step in plan.steps:
        validate_skill_capabilities(get_skill(step.skill), resolution.backend)
    return resolution
