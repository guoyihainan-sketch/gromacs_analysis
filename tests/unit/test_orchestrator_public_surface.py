"""Production entrypoints must not expose test-only or deleted wrappers."""

from __future__ import annotations

import inspect
import os

import pytest

from gmx_agent.core.orchestrator import default_worker_count, execute_plan_layer


def test_default_worker_count_uses_cpu_and_step_count(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(os, "cpu_count", lambda: 8)
    assert default_worker_count(step_count=1, workers_override=None) == 1
    assert default_worker_count(step_count=4, workers_override=None) == 4
    assert default_worker_count(step_count=99, workers_override=None) == 8
    assert default_worker_count(step_count=99, workers_override=3) == 3


def test_run_from_targets_does_not_accept_executor_factory() -> None:
    from gmx_agent.cli.run_execute import run_from_targets

    assert "executor_factory" not in inspect.signature(run_from_targets).parameters


def test_execute_plan_does_not_accept_executor_factory() -> None:
    from gmx_agent.core.run_lifecycle import execute_plan

    assert "executor_factory" not in inspect.signature(execute_plan).parameters


def test_execute_plan_layer_requires_existing_executor() -> None:
    params = inspect.signature(execute_plan_layer).parameters
    assert "executor_factory" not in params
    assert params["executor"].default is inspect.Parameter.empty


def test_plan_execution_request_is_not_public() -> None:
    import gmx_agent.core.orchestrator as orchestrator

    assert "PlanExecutionRequest" not in orchestrator.__all__
    assert not hasattr(orchestrator, "PlanExecutionRequest")


def test_persist_interrupted_metadata_is_not_public() -> None:
    import gmx_agent.core.run_lifecycle as run_lifecycle

    assert "persist_interrupted_metadata" not in run_lifecycle.__all__
    assert not hasattr(run_lifecycle, "persist_interrupted_metadata")


def test_interrupt_exit_has_no_private_wrapper() -> None:
    import gmx_agent.cli.run_execute as run_execute

    assert hasattr(run_execute, "persist_interrupted_and_exit")
    assert not hasattr(run_execute, "_persist_interrupted_and_exit")
