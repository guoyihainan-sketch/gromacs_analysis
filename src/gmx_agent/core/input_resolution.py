"""Shared trajectory/topology path resolution for trajectory-consuming skills."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from gmx_agent.core.errors import UserInputError


class TrajectoryInputParams(Protocol):
    demo: bool
    trajectory: Path | None
    topology: Path | None


def require_existing_trajectory_files(topology: Path, trajectory: Path) -> None:
    for cli_flag, path in (("--topology", topology), ("--trajectory", trajectory)):
        if not path.exists():
            raise UserInputError(
                f"{cli_flag} file not found: {path}. Check the path, or pass --demo to "
                "run against the bundled MDAnalysis sample trajectory instead."
            )


def resolve_demo_trajectory_files() -> tuple[Path, Path]:
    try:
        from MDAnalysis.tests.datafiles import DCD, PSF
    except ImportError as exc:
        raise UserInputError(
            "The --demo dataset requires the optional 'MDAnalysisTests' package, "
            "which is not installed. Install it with `uv sync --group test`, or "
            "supply --trajectory and --topology to analyse your own data."
        ) from exc
    return Path(PSF), Path(DCD)


def resolve_boxed_demo_trajectory_files() -> tuple[Path, Path]:
    """MDAnalysisTests coordinates that carry a unit cell (unlike AdK PSF/DCD).

    `--demo` stays on the boxless AdK trajectory so the README first command
    is unchanged. This pair is the additive path that actually runs the PBC
    heuristics (a known centre-of-mass jump on five boxed frames).
    """
    try:
        from MDAnalysis.tests.datafiles import COORDINATES_GRO, COORDINATES_XTC
    except ImportError as exc:
        raise UserInputError(
            "The boxed demo dataset requires the optional 'MDAnalysisTests' "
            "package, which is not installed. Install it with "
            "`uv sync --group test`, or supply --trajectory and --topology "
            "to analyse your own data."
        ) from exc
    return Path(COORDINATES_GRO), Path(COORDINATES_XTC)


def resolve_trajectory_input_paths(params: TrajectoryInputParams) -> tuple[Path, Path]:
    if params.demo:
        return resolve_demo_trajectory_files()
    if params.trajectory is None or params.topology is None:
        raise UserInputError("Both --trajectory and --topology are required unless --demo is set.")
    topology, trajectory = params.topology, params.trajectory
    require_existing_trajectory_files(topology, trajectory)
    return topology, trajectory


__all__ = [
    "TrajectoryInputParams",
    "require_existing_trajectory_files",
    "resolve_boxed_demo_trajectory_files",
    "resolve_demo_trajectory_files",
    "resolve_trajectory_input_paths",
]
