"""Metric JSON round-trip seam: `--resume` rebuilds `Metric`s from trace.json
via `_metrics_to_json`/`_metrics_from_json`. Every `MetricKind` must survive
the round trip with its original type, not get coerced to `float()`.
"""

from __future__ import annotations

from gmx_agent.core.run_serialization import metrics_from_json, metrics_to_json
from gmx_agent.core.skill import Metric, MetricKind


def test_text_metric_round_trips_as_prose_not_a_float() -> None:
    metrics = {
        "flexible_regions": Metric("33-59, 124-133, 140-157", kind=MetricKind.TEXT),
    }

    restored = metrics_from_json(metrics_to_json(metrics))

    assert restored["flexible_regions"].value == "33-59, 124-133, 140-157"
    assert restored["flexible_regions"].kind is MetricKind.TEXT


def test_boolean_metric_round_trips_as_true_not_1_0() -> None:
    metrics = {"converged": Metric(1.0, kind=MetricKind.BOOLEAN)}

    restored = metrics_from_json(metrics_to_json(metrics))

    assert restored["converged"].value is True
    assert restored["converged"].kind is MetricKind.BOOLEAN


def test_boolean_metric_false_round_trips_as_false_not_0_0() -> None:
    metrics = {"converged": Metric(0.0, kind=MetricKind.BOOLEAN)}

    restored = metrics_from_json(metrics_to_json(metrics))

    assert restored["converged"].value is False
    assert restored["converged"].kind is MetricKind.BOOLEAN


def test_count_metric_round_trips_as_a_number() -> None:
    metrics = {"n_frames": Metric(98.0, kind=MetricKind.COUNT)}

    restored = metrics_from_json(metrics_to_json(metrics))

    assert restored["n_frames"].value == 98.0
    assert restored["n_frames"].kind is MetricKind.COUNT


def test_float_metric_round_trips_unchanged() -> None:
    metrics = {"rmsd_mean": Metric(0.437884, unit="nm")}

    restored = metrics_from_json(metrics_to_json(metrics))

    assert restored["rmsd_mean"].value == 0.437884
    assert restored["rmsd_mean"].unit == "nm"
    assert restored["rmsd_mean"].kind is MetricKind.FLOAT
