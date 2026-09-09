"""Pure aggregation/parsing seams of `core.benchmark` (ticket 27).

Real process-pool and MDAnalysis-backed measurement is covered by
`tests/integration/test_cli_benchmark.py`; this file stays fast by testing
the statistics and CLI-argument parsing in isolation from any actual skill
execution.
"""

from __future__ import annotations

import os

import pytest

from gmx_agent.cli.benchmark import parse_int_list, parse_skill_list
from gmx_agent.config.settings import Settings
from gmx_agent.core.benchmark import (
    EnvironmentInfo,
    build_dimension_result,
    collect_environment_info,
    run_benchmark,
    run_cross_task_dimension,
    select_frame_parallel_skill,
)
from gmx_agent.core.errors import InternalError, UserInputError


def test_build_dimension_result_speedup_relative_to_first_worker_value() -> None:
    result = build_dimension_result(
        label="cross_task",
        subject="rmsd,rmsf",
        worker_values=[1, 2, 4],
        duration_samples=[[1.0, 1.0, 1.0], [0.5, 0.6, 0.55], [0.3, 0.25, 0.28]],
    )

    assert [point.workers for point in result.points] == [1, 2, 4]
    assert result.points[0].duration_s == pytest.approx(1.0)
    assert result.points[0].speedup == pytest.approx(1.0)
    # median of [0.5, 0.6, 0.55] is 0.55
    assert result.points[1].duration_s == pytest.approx(0.55)
    assert result.points[1].speedup == pytest.approx(1.0 / 0.55)
    assert result.points[2].samples_s == (0.3, 0.25, 0.28)


def test_build_dimension_result_uses_median_not_mean_to_resist_one_slow_repeat() -> None:
    # A single outlier repeat (e.g. one-off scheduling jitter) must not move
    # the reported duration as far as it would move a mean.
    result = build_dimension_result(
        label="frame_parallel",
        subject="rmsd",
        worker_values=[1],
        duration_samples=[[0.10, 0.11, 5.0]],
    )

    assert result.points[0].duration_s == pytest.approx(0.11)


def test_build_dimension_result_rejects_mismatched_lengths() -> None:
    with pytest.raises(InternalError):
        build_dimension_result(
            label="cross_task",
            subject="rmsd",
            worker_values=[1, 2],
            duration_samples=[[1.0]],
        )


def test_parse_int_list_accepts_comma_separated_positive_integers() -> None:
    assert parse_int_list("1, 2,4", flag="--workers") == [1, 2, 4]


def test_parse_int_list_rejects_non_integer_values() -> None:
    with pytest.raises(UserInputError):
        parse_int_list("1,two,4", flag="--workers")


def test_parse_int_list_rejects_zero_or_negative_values() -> None:
    with pytest.raises(UserInputError):
        parse_int_list("1,0", flag="--workers")


def test_parse_int_list_rejects_empty_input() -> None:
    with pytest.raises(UserInputError):
        parse_int_list("", flag="--workers")


def test_parse_skill_list_accepts_known_registered_skills() -> None:
    assert parse_skill_list("rmsd, rmsf") == ["rmsd", "rmsf"]


def test_parse_skill_list_rejects_unknown_skill_name() -> None:
    with pytest.raises(UserInputError):
        parse_skill_list("rmsd,not_a_real_skill")


def test_select_frame_parallel_skill_picks_first_supported_skill() -> None:
    assert select_frame_parallel_skill(["rmsf", "rmsd", "hbond"]) == "rmsd"


def test_select_frame_parallel_skill_returns_none_when_no_skill_supports_it() -> None:
    assert select_frame_parallel_skill(["rmsf", "pca"]) is None


def test_collect_environment_info_reports_real_cpu_count_and_demo_trajectory_shape() -> None:
    info = collect_environment_info()

    assert isinstance(info, EnvironmentInfo)
    assert info.cpu_count == os.cpu_count()
    # The bundled AdK PSF/DCD trajectory every skill's --demo already uses.
    assert info.n_frames == 98
    assert info.n_atoms == 3341
    assert info.memory_bytes is None or info.memory_bytes > 0


def test_run_cross_task_dimension_builds_plan_and_params_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plan_calls: list[list[str]] = []
    param_calls: list[list[str]] = []

    def fake_plan(skills: list[str], **_kwargs: object) -> object:
        from gmx_agent.core.dag import build_execution_plan
        from gmx_agent.skills.registry import get_skill

        plan_calls.append(list(skills))
        return build_execution_plan(skills, get_skill=get_skill)

    def fake_params(skill_names: list[str], kwargs: dict[str, object]) -> object:
        from gmx_agent.core.params import build_params_for_skills

        param_calls.append(list(skill_names))
        return build_params_for_skills(skill_names, kwargs)

    monkeypatch.setattr("gmx_agent.core.benchmark.build_execution_plan", fake_plan)
    monkeypatch.setattr("gmx_agent.core.benchmark.build_params_for_skills", fake_params)
    monkeypatch.setattr(
        "gmx_agent.core.benchmark.execute_execution_plan",
        lambda *_args, **_kwargs: [],
    )

    run_cross_task_dimension(
        ["rmsd", "rmsf"],
        [1, 2, 4],
        repeats=1,
        settings=Settings(),
    )
    assert len(plan_calls) == 1
    assert len(param_calls) == 1


def test_auto_default_backend_does_not_raise_internal_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "gmx_agent.core.benchmark.execute_execution_plan",
        lambda *_args, **_kwargs: [],
    )
    monkeypatch.setattr(
        "gmx_agent.core.benchmark._call_frame_parallel_backend_method",
        lambda *_args, **_kwargs: None,
    )

    run_benchmark(
        skills=["rmsd"],
        worker_values=[1],
        repeats=1,
        settings=Settings(default_backend="auto"),
    )
