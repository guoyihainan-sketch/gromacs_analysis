"""Shared trajectory-input Params fields and helpers for analysis skills."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from gmx_agent.core.artifact import InputFile, describe_input_file
from gmx_agent.core.errors import UserInputError
from gmx_agent.core.input_resolution import resolve_trajectory_input_paths as _resolve_input_paths
from gmx_agent.core.pbc import WHOLE_SYSTEM_SELECTION
from gmx_agent.core.skill import PbcCheckInputs


def selection_field(*, description: str) -> Any:
    return Field(default="protein and name CA", description=description)


_TRAJECTORY_FIELD = Field(
    default=None,
    description="Trajectory path (.dcd/.xtc). Required unless --demo.",
)
_TOPOLOGY_FIELD = Field(
    default=None,
    description="Topology path (.psf/.gro/.pdb). Required unless --demo.",
)
_DEMO_FIELD = Field(
    default=False,
    description="Use bundled MDAnalysis AdK test trajectory. Default: False.",
)
_SELECTION_FIELD = selection_field(
    description="MDAnalysis atom selection. Default: protein and name CA.",
)
_START_FIELD = Field(
    default=None,
    ge=0,
    description="Inclusive 0-based first frame. Default: trajectory start.",
)
_STOP_FIELD = Field(
    default=None,
    ge=0,
    description="Exclusive 0-based stop frame. Default: trajectory end.",
)
_STRIDE_FIELD = Field(
    default=1,
    ge=1,
    description="Keep every Nth frame after start. Default: 1.",
)


class TrajectoryInputParams(BaseModel):
    trajectory: Path | None = _TRAJECTORY_FIELD
    topology: Path | None = _TOPOLOGY_FIELD
    demo: bool = _DEMO_FIELD
    start: int | None = _START_FIELD
    stop: int | None = _STOP_FIELD
    stride: int = _STRIDE_FIELD


class TrajectorySelectionParams(TrajectoryInputParams):
    selection: str = _SELECTION_FIELD


def sliced_frame_indices(
    n_frames: int,
    *,
    start: int | None = None,
    stop: int | None = None,
    stride: int = 1,
) -> list[int]:
    """Absolute 0-based frames kept by a Python slice ``[start:stop:stride]``."""
    if stride < 1:
        raise UserInputError(f"--stride {stride} must be >= 1.")
    frames = list(range(n_frames))[start:stop:stride]
    if not frames:
        raise UserInputError(
            f"frame range start={start!r} stop={stop!r} stride={stride} "
            f"selected no frames from a trajectory of {n_frames} frame(s)."
        )
    return frames


def select_absolute_frames(
    frame_index: list[int],
    *,
    start: int | None = None,
    stop: int | None = None,
    stride: int = 1,
) -> list[int]:
    """Positions into ``frame_index`` whose absolute frame numbers survive the slice.

    Default start/stop/stride keeps every stored point, including a projection
    that pca already reduced. A non-default slice filters by those absolute
    numbers so ``gmxa run fel --start …`` after a full pca, and a shared
    slice copied onto both pca and fel, agree.
    """
    if start is None and stop is None and stride == 1:
        return list(range(len(frame_index)))
    n_orig = max(frame_index, default=-1) + 1
    if stop is not None:
        n_orig = max(n_orig, stop)
    wanted = set(sliced_frame_indices(n_orig, start=start, stop=stop, stride=stride))
    kept = [index for index, frame in enumerate(frame_index) if frame in wanted]
    if not kept:
        raise UserInputError(
            f"frame range start={start!r} stop={stop!r} stride={stride} "
            "selected no frames from the stored projection."
        )
    return kept


def describe_trajectory_inputs(
    params: TrajectoryInputParams, *, strict_hash: bool = False
) -> list[InputFile]:
    topology, trajectory = _resolve_input_paths(params)
    # Always hash topology/trajectory content. (path, size, mtime) alone
    # misses a same-size replacement that preserves mtime (`cp -p`).
    # `--strict-hash` still hashes any additional non-trajectory inputs.
    _ = strict_hash
    return [
        describe_input_file(topology, strict_hash=True),
        describe_input_file(trajectory, strict_hash=True),
    ]


def pbc_check_trajectory_inputs(
    params: TrajectoryInputParams, *, selection: str = WHOLE_SYSTEM_SELECTION
) -> PbcCheckInputs:
    """Default `selection` is the whole system, for skills (like `hbond`) that
    do not restrict themselves to one group. The span criterion in
    `core/pbc.py` then measures each molecule separately, so a solvated box
    reads as its solute plus many small waters rather than one box-wide blob
    -- but only where the topology's bonds identify molecules, otherwise it
    drops to single residues. A whole-system selection reports the check as
    limited whenever coverage is short of every connectable atom, not only
    when molecules fail the identification gate. A caller that can name a
    selection should pass it: a named selection's bounding box is what the
    criterion falls back to instead, on a `.gro` or an ordinary `.pdb`.
    """
    topology, trajectory = _resolve_input_paths(params)
    return PbcCheckInputs(topology=topology, trajectory=trajectory, selection=selection)
