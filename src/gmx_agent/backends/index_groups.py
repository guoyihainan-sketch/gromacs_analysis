"""GROMACS index-group name resolution (FR-BE-6).

Resolves group *names* (``Protein``, ``Backbone``, ``C-alpha``, …) to the
0-based indices GROMACS interactive tools expect. Hard-coded group numbers
are forbidden — they silently compute the wrong atoms when the system changes.
"""

from __future__ import annotations

import functools
import re
import tempfile
from pathlib import Path

from gmx_agent.backends.gmx_subprocess import run_gmx_command
from gmx_agent.core.errors import BackendError, UserInputError

_GROUP_HEADER = re.compile(r"^\[\s*(.+?)\s*\]\s*$")


def parse_ndx_text(text: str) -> dict[str, int]:
    """Parse ``.ndx`` file contents into group name -> 0-based index."""
    groups: dict[str, int] = {}
    index = 0
    current_name: str | None = None

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith(";"):
            continue
        header = _GROUP_HEADER.match(line)
        if header is not None:
            current_name = header.group(1)
            groups[current_name] = index
            index += 1
            continue
        if current_name is None:
            continue
        # Atom numbers follow the header; presence confirms the group block.
        _ = line

    return groups


def parse_ndx_file(path: Path) -> dict[str, int]:
    return parse_ndx_text(path.read_text(encoding="utf-8"))


def format_available_groups(groups: dict[str, int]) -> str:
    ordered = sorted(groups.items(), key=lambda item: item[1])
    return ", ".join(f"{name!r} (#{index})" for name, index in ordered)


def resolve_group_index(group_name: str, groups: dict[str, int]) -> int:
    """Return the 0-based GROMACS index for ``group_name``."""
    if not groups:
        raise BackendError("no index groups available to resolve")

    if group_name in groups:
        return groups[group_name]

    lowered = group_name.casefold()
    for name, index in groups.items():
        if name.casefold() == lowered:
            return index

    available = format_available_groups(groups)
    raise UserInputError(
        f"index group {group_name!r} not found in this system. Available groups: {available}"
    )


def _default_ndx_candidates(topology: Path) -> list[Path]:
    candidates = [topology.with_suffix(".ndx")]
    stem = topology.name
    for suffix in (".tpr", ".gro", ".pdb"):
        if stem.endswith(suffix):
            candidates.append(topology.with_name(stem[: -len(suffix)] + ".ndx"))
    return candidates


def sibling_index_file(topology: Path) -> Path | None:
    """Return the sibling ``.ndx`` that ``load_index_groups`` would parse, if any.

    ``gmx make_ndx`` fallbacks write a temp file that is deleted on return, so
    those have no path to pass as ``gmx rms -n``.
    """
    for candidate in _default_ndx_candidates(topology.resolve()):
        if candidate.is_file():
            return candidate
    return None


@functools.lru_cache(maxsize=32)
def _load_index_groups_cached(topology: str, mtime_ns: int) -> dict[str, int]:
    path = Path(topology)
    for candidate in _default_ndx_candidates(path):
        if candidate.is_file():
            return parse_ndx_file(candidate)

    with tempfile.TemporaryDirectory(prefix="gmx-agent-ndx-") as tmp:
        out_ndx = Path(tmp) / "index.ndx"
        completed = run_gmx_command(
            ["make_ndx", "-f", topology, "-o", str(out_ndx)],
            stdin="q\n",
            timeout_s=120,
        )
        if completed.returncode != 0 or not out_ndx.is_file():
            stderr = completed.stderr.strip() or completed.stdout.strip() or "unknown error"
            raise BackendError(f"gmx make_ndx failed while building index groups: {stderr}")
        return parse_ndx_file(out_ndx)


def load_index_groups(topology: Path) -> dict[str, int]:
    """Load group-name mapping from a sibling ``.ndx`` file or ``gmx make_ndx``."""
    resolved = topology.resolve()
    mtime_ns = resolved.stat().st_mtime_ns if resolved.is_file() else 0
    return dict(_load_index_groups_cached(str(resolved), mtime_ns))
