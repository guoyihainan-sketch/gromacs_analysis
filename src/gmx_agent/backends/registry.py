"""Backend name -> instance lookup.

Two backends are registered (`mdanalysis`, `gmx`). Name strings from the CLI
and config resolve here. The gmx backend is shipped; it has not earned
`verified-against-gmx`.
"""

from __future__ import annotations

from gmx_agent.backends.base import Backend
from gmx_agent.backends.gmx_backend import GmxBackend
from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend
from gmx_agent.config.settings import Settings
from gmx_agent.core.errors import InternalError

_BACKENDS: dict[str, type[Backend]] = {
    MDAnalysisBackend.name: MDAnalysisBackend,
    GmxBackend.name: GmxBackend,
}


def resolve_backend(name: str, settings: Settings | None = None) -> Backend:
    try:
        backend_cls = _BACKENDS[name]
    except KeyError:
        known = ", ".join(sorted(_BACKENDS)) or "(none registered)"
        raise InternalError(f"unknown compute backend '{name}'; known backends: {known}") from None
    if backend_cls is GmxBackend:
        return GmxBackend(settings=settings)
    return backend_cls()
