"""Shared trajectory-input Params fields and helpers for analysis skills."""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field

from gmx_agent.core.artifact import InputFile, describe_input_file
from gmx_agent.core.input_resolution import resolve_trajectory_input_paths as _resolve_input_paths

_TRAJECTORY_FIELD = Field(
    default=None,
    description=(
        "Path to the trajectory file (e.g. .dcd/.xtc). Required unless --demo is "
        "set. Default: None, since there is no sensible trajectory to guess."
    ),
)
_TOPOLOGY_FIELD = Field(
    default=None,
    description=(
        "Path to the topology file (e.g. .psf/.gro/.pdb) describing the same "
        "system as --trajectory. Required unless --demo is set. Default: None."
    ),
)
_DEMO_FIELD = Field(
    default=False,
    description=(
        "Run against the bundled MDAnalysis AdK test trajectory (from the "
        "optional MDAnalysisTests package) instead of --trajectory/--topology. "
        "Default: False, so real data is used whenever it is supplied."
    ),
)
_SELECTION_FIELD = Field(
    default="protein and name CA",
    description=(
        "MDAnalysis atom selection string. Default: 'protein and name CA', matching "
        "the alpha-carbon convention used by the other bundled-demo skills."
    ),
)


class TrajectoryInputParams(BaseModel):
    trajectory: Path | None = _TRAJECTORY_FIELD
    topology: Path | None = _TOPOLOGY_FIELD
    demo: bool = _DEMO_FIELD


class TrajectorySelectionParams(TrajectoryInputParams):
    selection: str = _SELECTION_FIELD


def describe_trajectory_inputs(
    params: TrajectoryInputParams, *, strict_hash: bool = False
) -> list[InputFile]:
    topology, trajectory = _resolve_input_paths(params)
    return [
        describe_input_file(topology, strict_hash=strict_hash),
        describe_input_file(trajectory, strict_hash=strict_hash),
    ]


def pbc_check_trajectory_inputs(params: TrajectoryInputParams) -> tuple[Path, Path]:
    return _resolve_input_paths(params)
