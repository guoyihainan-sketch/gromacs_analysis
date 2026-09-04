"""Backend name -> instance lookup.

One backend exists today; this still earns its place because the CLI and
config both refer to backends by name string, and that string must resolve
consistently in one place.
"""

from __future__ import annotations

from gmx_agent.backends.base import Backend
from gmx_agent.backends.gmx_backend import GmxBackend
from gmx_agent.backends.gmx_subprocess import probe_gmx_available
from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend
from gmx_agent.core.errors import InternalError

_BACKENDS: dict[str, type[Backend]] = {
    MDAnalysisBackend.name: MDAnalysisBackend,
    GmxBackend.name: GmxBackend,
}


def resolve_backend(name: str) -> Backend:
    try:
        backend_cls = _BACKENDS[name]
    except KeyError:
        known = ", ".join(sorted(_BACKENDS)) or "(none registered)"
        raise InternalError(f"unknown compute backend '{name}'; known backends: {known}") from None
    return backend_cls()


def is_backend_available(name: str) -> bool:
    if name == GmxBackend.name:
        return probe_gmx_available()
    return name == MDAnalysisBackend.name
