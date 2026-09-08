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


def test_parse_ndx_text_maps_names_to_one_based_indices() -> None:
    groups = parse_ndx_text(
        "[ Protein ]\n 1 2\n[ Backbone ]\n 3\n[ C-alpha ]\n 4 5\n",
    )
    assert groups == {"Protein": 1, "Backbone": 2, "C-alpha": 3}


def test_parse_ndx_file_fixture() -> None:
    groups = parse_ndx_file(_FIXTURES / "sample.ndx")
    assert groups["Protein"] == 1
    assert groups["Backbone"] == 2
    assert groups["C-alpha"] == 3


def test_resolve_group_index_exact_and_case_insensitive() -> None:
    groups = {"Protein": 1, "C-alpha": 2}
    assert resolve_group_index("Protein", groups) == 1
    assert resolve_group_index("c-alpha", groups) == 2


def test_missing_group_lists_all_available_names() -> None:
    groups = {"Protein": 1, "Backbone": 2}
    with pytest.raises(UserInputError, match="Available groups"):
        resolve_group_index("Water", groups)
    with pytest.raises(UserInputError) as exc_info:
        resolve_group_index("Ion", groups)
    message = str(exc_info.value)
    assert "'Protein' (#1)" in message
    assert "'Backbone' (#2)" in message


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
    assert first == second == {"Protein": 1}
    assert len(calls) == 1

    topology.write_text("dummy-changed\n")
    load_index_groups(topology)
    assert len(calls) == 2
