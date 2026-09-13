"""Discover topology / trajectory / index files in a user data directory.

This module invents nothing: it only lists candidates and, when the pairing
is unambiguous, returns a concrete ``DiscoveredInputs`` value.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from gmx_agent.core.errors import UserInputError

TOPOLOGY_SUFFIXES: frozenset[str] = frozenset({".tpr", ".gro", ".pdb", ".psf", ".top"})
TRAJECTORY_SUFFIXES: frozenset[str] = frozenset({".xtc", ".trr", ".dcd", ".nc", ".crd"})
INDEX_SUFFIXES: frozenset[str] = frozenset({".ndx"})


@dataclass(frozen=True)
class DataDirInventory:
    data_dir: Path
    topologies: tuple[Path, ...]
    trajectories: tuple[Path, ...]
    indexes: tuple[Path, ...]

    def summary_lines(self) -> list[str]:
        lines = [f"data_dir: {self.data_dir}"]
        lines.append(
            "topologies: " + (", ".join(path.name for path in self.topologies) or "(none)")
        )
        lines.append(
            "trajectories: " + (", ".join(path.name for path in self.trajectories) or "(none)")
        )
        lines.append("indexes: " + (", ".join(path.name for path in self.indexes) or "(none)"))
        return lines


@dataclass(frozen=True)
class DiscoveredInputs:
    topology: Path
    trajectory: Path
    index: Path | None = None


def _list_by_suffix(data_dir: Path, suffixes: frozenset[str]) -> tuple[Path, ...]:
    found: list[Path] = []
    for path in sorted(data_dir.iterdir()):
        if not path.is_file():
            continue
        if path.suffix.lower() in suffixes:
            found.append(path.resolve())
    return tuple(found)


def _dir_is_readable(path: Path) -> bool:
    try:
        next(path.iterdir(), None)
        return True
    except OSError:
        return False


def inventory_data_dir(data_dir: Path) -> DataDirInventory:
    """Non-recursive scan. Missing / not-a-dir / unreadable → UserInputError with next action."""
    root = data_dir.expanduser()
    if not root.exists():
        raise UserInputError(
            f"--data-dir not found: {root}. Create the directory or pass an existing path."
        )
    if not root.is_dir():
        raise UserInputError(f"--data-dir must be a directory: {root}")
    if not _dir_is_readable(root):
        raise UserInputError(f"--data-dir is not readable: {root}")
    return DataDirInventory(
        data_dir=root.resolve(),
        topologies=_list_by_suffix(root, TOPOLOGY_SUFFIXES),
        trajectories=_list_by_suffix(root, TRAJECTORY_SUFFIXES),
        indexes=_list_by_suffix(root, INDEX_SUFFIXES),
    )


def resolve_discovered_inputs(inventory: DataDirInventory) -> DiscoveredInputs:
    """Pick a single topology/trajectory pair or raise an actionable error."""
    if not inventory.topologies:
        raise UserInputError(
            f"No topology file found in {inventory.data_dir}. "
            f"Expected one of: {', '.join(sorted(TOPOLOGY_SUFFIXES))}. "
            "Add a structure file, or pass --topology explicitly."
        )
    if not inventory.trajectories:
        raise UserInputError(
            f"No trajectory file found in {inventory.data_dir}. "
            f"Expected one of: {', '.join(sorted(TRAJECTORY_SUFFIXES))}. "
            "Add a trajectory file, or pass --trajectory explicitly."
        )

    matched = [
        (topology, trajectory)
        for topology in inventory.topologies
        for trajectory in inventory.trajectories
        if topology.stem.lower() == trajectory.stem.lower()
    ]
    if len(matched) == 1:
        topology, trajectory = matched[0]
    elif len(matched) > 1:
        pairs = ", ".join(f"{topology.name}+{trajectory.name}" for topology, trajectory in matched)
        raise UserInputError(
            f"Ambiguous topology/trajectory pairs in {inventory.data_dir}: {pairs}. "
            "Rename so only one pair shares a basename, or pass --topology and "
            "--trajectory explicitly."
        )
    elif len(inventory.topologies) == 1 and len(inventory.trajectories) == 1:
        topology = inventory.topologies[0]
        trajectory = inventory.trajectories[0]
    else:
        topo_names = ", ".join(path.name for path in inventory.topologies)
        traj_names = ", ".join(path.name for path in inventory.trajectories)
        raise UserInputError(
            f"Could not uniquely pair files in {inventory.data_dir}. "
            f"Topologies: {topo_names}. Trajectories: {traj_names}. "
            "Use matching basenames, keep one of each, or pass --topology and "
            "--trajectory explicitly."
        )

    index: Path | None = None
    if len(inventory.indexes) == 1:
        index = inventory.indexes[0]
    elif len(inventory.indexes) > 1:
        sibling = [
            path
            for path in inventory.indexes
            if path.stem.lower() == topology.stem.lower()
            or path.stem.lower() == trajectory.stem.lower()
        ]
        if len(sibling) == 1:
            index = sibling[0]

    return DiscoveredInputs(topology=topology, trajectory=trajectory, index=index)


def discover_inputs_from_data_dir(data_dir: Path) -> DiscoveredInputs:
    return resolve_discovered_inputs(inventory_data_dir(data_dir))


__all__ = [
    "DataDirInventory",
    "DiscoveredInputs",
    "INDEX_SUFFIXES",
    "TOPOLOGY_SUFFIXES",
    "TRAJECTORY_SUFFIXES",
    "discover_inputs_from_data_dir",
    "inventory_data_dir",
    "resolve_discovered_inputs",
]
