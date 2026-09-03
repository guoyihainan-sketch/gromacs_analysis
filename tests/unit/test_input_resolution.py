"""Shared trajectory/topology input resolution (ticket 33 item 1)."""

from __future__ import annotations

from pathlib import Path

import pytest

from gmx_agent.core.errors import UserInputError
from gmx_agent.core.input_resolution import resolve_trajectory_input_paths
from gmx_agent.skills.gyrate.skill import GyrateParams
from gmx_agent.skills.hbond.skill import HbondParams
from gmx_agent.skills.pca.skill import PcaParams
from gmx_agent.skills.rmsd.skill import RmsdParams
from gmx_agent.skills.rmsf.skill import RmsfParams


def test_resolve_demo_paths_for_each_skill_params_model() -> None:
    for params in (
        RmsdParams(demo=True),
        RmsfParams(demo=True),
        HbondParams(demo=True),
        GyrateParams(demo=True),
        PcaParams(demo=True),
    ):
        topology, trajectory = resolve_trajectory_input_paths(params)
        assert topology.exists()
        assert trajectory.exists()


def test_missing_paths_raises_unless_demo() -> None:
    with pytest.raises(UserInputError, match="Both --trajectory and --topology are required"):
        resolve_trajectory_input_paths(RmsdParams())


def test_missing_topology_file_uses_topology_flag_in_error(tmp_path: Path) -> None:
    trajectory = tmp_path / "traj.dcd"
    trajectory.write_bytes(b"x")
    topology = tmp_path / "missing.psf"
    with pytest.raises(UserInputError, match="--topology file not found"):
        resolve_trajectory_input_paths(
            RmsdParams(trajectory=trajectory, topology=topology),
        )


def test_missing_trajectory_file_uses_trajectory_flag_in_error(tmp_path: Path) -> None:
    topology = tmp_path / "top.psf"
    topology.write_bytes(b"x")
    trajectory = tmp_path / "missing.dcd"
    with pytest.raises(UserInputError, match="--trajectory file not found"):
        resolve_trajectory_input_paths(
            RmsdParams(trajectory=trajectory, topology=topology),
        )
