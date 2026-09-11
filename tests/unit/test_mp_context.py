"""Process-pool start method and forkserver preload (pytest has no useful __main__)."""

from __future__ import annotations

import ast
import multiprocessing
import subprocess
import sys


def test_process_pool_preloads_orchestrator_module() -> None:
    """A pooled plan must preload this package; stdlib default is ``["__main__"]``."""
    script = """
import multiprocessing
import tempfile
from pathlib import Path

from gmx_agent.config.settings import Settings
from gmx_agent.core.dag import build_execution_plan
from gmx_agent.core.orchestrator import execute_execution_plan
from gmx_agent.skills.registry import get_skill
from gmx_agent.skills.rmsd.skill import RmsdParams
from gmx_agent.skills.rmsf.skill import RmsfParams

plan = build_execution_plan(["rmsd", "rmsf"], get_skill=get_skill)
assert any(len(layer) > 1 for layer in plan.layers), plan.layers
with tempfile.TemporaryDirectory() as tmp:
    outcomes = execute_execution_plan(
        plan,
        params_by_skill={
            "rmsd": RmsdParams(demo=True),
            "rmsf": RmsfParams(demo=True),
        },
        trace_id="mp-preload",
        run_dir=Path(tmp),
        backend_name="mdanalysis",
        settings=Settings(),
        strict_hash=False,
        max_workers=2,
        use_process_pool=True,
    )
errors = [outcome.error for outcome in outcomes if outcome.error is not None]
assert not errors, errors
if "forkserver" in multiprocessing.get_all_start_methods():
    from multiprocessing.forkserver import _forkserver

    print(repr(("forkserver", list(_forkserver._preload_modules))))
else:
    print(repr(("spawn", [])))
"""
    completed = subprocess.run(
        [sys.executable, "-c", script],
        check=True,
        capture_output=True,
        text=True,
    )
    kind, preload = ast.literal_eval(completed.stdout.strip().splitlines()[-1])
    if "forkserver" in multiprocessing.get_all_start_methods():
        assert kind == "forkserver"
        assert "gmx_agent.core.orchestrator" in preload
    else:
        assert kind == "spawn"
