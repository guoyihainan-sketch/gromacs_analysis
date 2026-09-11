"""Index group parsing and name resolution (ticket 10)."""

from pathlib import Path

import pytest

from gmx_agent.backends.gmx_subprocess import GmxCommandResult
from gmx_agent.backends.index_groups import (
    _load_index_groups_cached,
    load_index_groups,
    parse_ndx_file,
    parse_ndx_text,
    resolve_group_index,
)
from gmx_agent.core.errors import UserInputError

_FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "gmx"


def test_parse_ndx_text_maps_names_to_zero_based_indices() -> None:
    groups = parse_ndx_text(
        "[ Protein ]\n 1 2\n[ Backbone ]\n 3\n[ C-alpha ]\n 4 5\n",
    )
    assert groups == {"Protein": 0, "Backbone": 1, "C-alpha": 2}


def test_parse_ndx_text_ignores_atom_number_lines_after_headers() -> None:
    groups = parse_ndx_text("[ Protein ]\n 1 2 3 4 5\n 6 7 8\n[ SOL ]\n 100 101 102\n")
    assert groups == {"Protein": 0, "SOL": 1}


def test_parse_ndx_text_matches_gromacs_zero_based_default_layout() -> None:
    # Default `gmx make_ndx` order; interactive prompts are 0-based
    # (Group 0 System … Group 4 Backbone … Group 5 MainChain).
    groups = parse_ndx_text(
        "[ System ]\n 1\n"
        "[ Protein ]\n 1\n"
        "[ Protein-H ]\n 1\n"
        "[ C-alpha ]\n 1\n"
        "[ Backbone ]\n 1\n"
        "[ MainChain ]\n 1\n"
        "[ MainChain+Cb ]\n 1\n"
        "[ MainChain+H ]\n 1\n"
        "[ SideChain ]\n 1\n"
        "[ SideChain-H ]\n 1\n"
    )
    assert groups["System"] == 0
    assert groups["Protein"] == 1
    assert groups["Protein-H"] == 2
    assert groups["C-alpha"] == 3
    assert groups["Backbone"] == 4
    assert groups["MainChain"] == 5


def test_parse_ndx_file_fixture() -> None:
    groups = parse_ndx_file(_FIXTURES / "sample.ndx")
    assert groups["Protein"] == 0
    assert groups["Backbone"] == 1
    assert groups["C-alpha"] == 2


def test_resolve_group_index_exact_and_case_insensitive() -> None:
    groups = {"Protein": 0, "C-alpha": 1}
    assert resolve_group_index("Protein", groups) == 0
    assert resolve_group_index("c-alpha", groups) == 1


def test_missing_group_lists_all_available_names() -> None:
    groups = {"Protein": 0, "Backbone": 1}
    with pytest.raises(UserInputError, match="Available groups"):
        resolve_group_index("Water", groups)
    with pytest.raises(UserInputError) as exc_info:
        resolve_group_index("Ion", groups)
    message = str(exc_info.value)
    assert "'Protein' (#0)" in message
    assert "'Backbone' (#1)" in message


def test_load_index_groups_runs_make_ndx_once_per_topology_mtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _load_index_groups_cached.cache_clear()
    topology = tmp_path / "sys.gro"
    topology.write_text("dummy\n")
    calls: list[list[str]] = []

    def fake_run(args: list[str], **_kwargs: object) -> GmxCommandResult:
        calls.append(list(args))
        out_ndx = Path(args[args.index("-o") + 1])
        out_ndx.write_text("[ Protein ]\n 1\n", encoding="utf-8")
        return GmxCommandResult(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("gmx_agent.backends.index_groups.run_gmx_command", fake_run)
    first = load_index_groups(topology)
    second = load_index_groups(topology)
    assert first == second == {"Protein": 0}
    assert len(calls) == 1

    topology.write_text("dummy-changed\n")
    load_index_groups(topology)
    assert len(calls) == 2
