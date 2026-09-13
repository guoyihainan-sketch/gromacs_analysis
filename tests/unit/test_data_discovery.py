"""Data-dir inventory and unique topology/trajectory pairing."""

from pathlib import Path

import pytest

from gmx_agent.core.data_discovery import discover_inputs_from_data_dir, inventory_data_dir
from gmx_agent.core.errors import UserInputError


def test_inventory_data_dir_missing_path_mentions_data_dir_flag(tmp_path: Path) -> None:
    missing = tmp_path / "does-not-exist"

    with pytest.raises(UserInputError, match="--data-dir"):
        inventory_data_dir(missing)


def test_one_gro_and_one_xtc_resolve_to_those_paths(tmp_path: Path) -> None:
    topology = tmp_path / "system.gro"
    trajectory = tmp_path / "system.xtc"
    topology.write_bytes(b"topology")
    trajectory.write_bytes(b"trajectory")

    discovered = discover_inputs_from_data_dir(tmp_path)

    assert discovered.topology == topology.resolve()
    assert discovered.trajectory == trajectory.resolve()
    assert discovered.index is None


def test_two_stem_matched_pairs_are_ambiguous_and_mention_topology(tmp_path: Path) -> None:
    (tmp_path / "run1.gro").write_bytes(b"t1")
    (tmp_path / "run1.xtc").write_bytes(b"f1")
    (tmp_path / "run2.gro").write_bytes(b"t2")
    (tmp_path / "run2.xtc").write_bytes(b"f2")

    with pytest.raises(UserInputError, match=r"(?s)[Aa]mbiguous.*--topology"):
        discover_inputs_from_data_dir(tmp_path)


def test_one_pdb_and_two_unmatched_xtc_cannot_uniquely_pair(tmp_path: Path) -> None:
    (tmp_path / "protein.pdb").write_bytes(b"top")
    (tmp_path / "prod.xtc").write_bytes(b"traj-a")
    (tmp_path / "eq.xtc").write_bytes(b"traj-b")

    with pytest.raises(UserInputError, match="(?s)uniquely pair.*protein.pdb.*eq.xtc.*prod.xtc"):
        discover_inputs_from_data_dir(tmp_path)


def test_two_ndx_uses_unique_sibling_matching_topology_stem(tmp_path: Path) -> None:
    topology = tmp_path / "system.gro"
    trajectory = tmp_path / "system.xtc"
    sibling = tmp_path / "system.ndx"
    other = tmp_path / "other.ndx"
    topology.write_bytes(b"top")
    trajectory.write_bytes(b"traj")
    sibling.write_bytes(b"idx-sibling")
    other.write_bytes(b"idx-other")

    discovered = discover_inputs_from_data_dir(tmp_path)

    assert discovered.index == sibling.resolve()


def test_two_unrelated_ndx_leave_index_unset(tmp_path: Path) -> None:
    (tmp_path / "system.gro").write_bytes(b"top")
    (tmp_path / "system.xtc").write_bytes(b"traj")
    (tmp_path / "foo.ndx").write_bytes(b"idx-a")
    (tmp_path / "bar.ndx").write_bytes(b"idx-b")

    discovered = discover_inputs_from_data_dir(tmp_path)

    assert discovered.index is None
