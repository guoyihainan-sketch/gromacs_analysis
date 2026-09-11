"""Orchestrator stub-skill fixtures. Shared registry archive lives in helpers."""

from __future__ import annotations

import importlib.util
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from gmx_agent.core.skill import Skill

# pytest puts ``tests/`` on sys.path, which shadows the repo-root ``tests`` package.
_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))
else:
    sys.path.remove(str(_REPO_ROOT))
    sys.path.insert(0, str(_REPO_ROOT))

# ``from conftest import …`` in sibling unit tests binds to this module, not
# ``tests/conftest.py``. Re-export the constants those files need.
_parent_spec = importlib.util.spec_from_file_location(
    "_tests_root_conftest",
    Path(__file__).resolve().parents[1] / "conftest.py",
)
assert _parent_spec is not None and _parent_spec.loader is not None
_parent = importlib.util.module_from_spec(_parent_spec)
_parent_spec.loader.exec_module(_parent)
LIGAND_MASSLESS_NAME = _parent.LIGAND_MASSLESS_NAME
PROTEIN_ATOMS_PER_RESIDUE = _parent.PROTEIN_ATOMS_PER_RESIDUE

from tests.unit.orchestrator_helpers import (  # noqa: E402
    archived_skill_registry,
    make_hold_skill,
    make_interrupt_and_ok_skills,
    make_log_stub_skill,
    make_order_skill,
    make_pbc_stub_skill,
    make_producer_consumer_skills,
    make_sleep_skill,
    make_slow_producer_consumer_skills,
    make_suicide_skill,
    make_three_layer_timeout_chain_skills,
    make_three_level_fail_chain_skills,
)


@pytest.fixture
def sleep_skill() -> Iterator[type[Skill[Any]]]:
    skill = make_sleep_skill()
    with archived_skill_registry(sleep_stub=skill):
        yield skill


@pytest.fixture
def dag_stub_skills() -> Iterator[tuple[type[Skill[Any]], type[Skill[Any]]]]:
    producer, consumer = make_producer_consumer_skills()
    with archived_skill_registry(producer_stub=producer, consumer_stub=consumer):
        yield producer, consumer


@pytest.fixture
def slow_and_fast_stubs(sleep_skill: type[Skill[Any]]) -> tuple[str, str]:
    from gmx_agent.skills import registry

    registry._REGISTRY["slow_stub"] = sleep_skill
    registry._REGISTRY["fast_stub"] = sleep_skill
    return "slow_stub", "fast_stub"


@pytest.fixture
def sentinel_order_skills() -> Iterator[tuple[str, str]]:
    skill = make_order_skill()
    with archived_skill_registry(slow_stub=skill, fast_stub=skill):
        yield "slow_stub", "fast_stub"


@pytest.fixture
def suicide_and_sleep_skills(sleep_skill: type[Skill[Any]]) -> str:
    from gmx_agent.skills import registry

    registry._REGISTRY["suicide_stub"] = make_suicide_skill()
    return "suicide_stub"


@pytest.fixture
def slow_producer_and_consumer_stubs() -> Iterator[tuple[str, str]]:
    producer, consumer = make_slow_producer_consumer_skills()
    with archived_skill_registry(slow_producer_stub=producer, consumer_stub=consumer):
        yield "slow_producer_stub", "consumer_stub"


@pytest.fixture
def parent_ctrl_c_skills() -> Iterator[tuple[str, str]]:
    skill = make_hold_skill()
    with archived_skill_registry(fast_hold_stub=skill, slow_hold_stub=skill):
        yield "fast_hold_stub", "slow_hold_stub"


@pytest.fixture
def interrupt_and_ok_skills() -> Iterator[tuple[str, str]]:
    interrupt, ok = make_interrupt_and_ok_skills()
    with archived_skill_registry(interrupt_stub=interrupt, ok_stub=ok):
        yield "interrupt_stub", "ok_stub"


@pytest.fixture
def three_layer_timeout_chain_skills() -> Iterator[tuple[str, str, str, str]]:
    timeout, producer, mid, final = make_three_layer_timeout_chain_skills()
    with archived_skill_registry(
        timeout_stub=timeout,
        producer_stub=producer,
        mid_stub=mid,
        final_stub=final,
    ):
        yield "timeout_stub", "producer_stub", "mid_stub", "final_stub"


@pytest.fixture
def three_level_fail_chain_skills() -> Iterator[tuple[str, str, str]]:
    ancestor, mid, grandchild = make_three_level_fail_chain_skills()
    with archived_skill_registry(
        fail_ancestor_stub=ancestor,
        mid_stub=mid,
        grandchild_stub=grandchild,
    ):
        yield "fail_ancestor_stub", "mid_stub", "grandchild_stub"


@pytest.fixture
def pbc_stub_skill(tmp_path: Path) -> Iterator[str]:
    topology = tmp_path / "pbc-stub.psf"
    trajectory = tmp_path / "pbc-stub.dcd"
    topology.write_text("top")
    trajectory.write_text("traj")
    with archived_skill_registry(pbc_stub=make_pbc_stub_skill()):
        yield "pbc_stub"


@pytest.fixture
def log_stub_skill() -> Iterator[str]:
    with archived_skill_registry(log_stub=make_log_stub_skill()):
        yield "log_stub"
