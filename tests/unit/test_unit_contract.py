"""Unit contract seam: discover skills and backend methods at runtime, never hardcode names."""

from __future__ import annotations

import dataclasses
import inspect
from pathlib import Path

from pydantic import BaseModel

import gmx_agent.skills  # noqa: F401 -- register built-in skills
from gmx_agent.backends.base import Backend
from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend
from gmx_agent.config.settings import Settings
from gmx_agent.core.artifact import ArtifactStore
from gmx_agent.core.skill import MetricKind, Skill, SkillContext
from gmx_agent.skills.registry import all_skills

NM_MAGNITUDE_UPPER_BOUND = 5.0


def _demo_trajectory_files() -> tuple[Path, Path]:
    from MDAnalysis.tests.datafiles import DCD, PSF

    return Path(PSF), Path(DCD)


def _skill_supports_demo(skill_cls: type[Skill[BaseModel]]) -> bool:
    params_model = skill_cls.Params
    # Skills with upstream requires cannot run standalone with an empty ArtifactStore.
    return (
        issubclass(params_model, BaseModel)
        and "demo" in params_model.model_fields
        and not skill_cls.requires
    )


def _make_skill_context(tmp_path: Path) -> SkillContext:
    return SkillContext(
        backend=MDAnalysisBackend(),
        settings=Settings(),
        trace_id="unit-contract",
        run_dir=tmp_path,
        artifacts=ArtifactStore(),
    )


def _discover_backend_compute_methods(backend: Backend) -> list[str]:
    return sorted(
        name
        for name in dir(backend)
        if name.startswith("compute_") and callable(getattr(backend, name))
    )


def _invoke_compute_method(
    backend: Backend, method_name: str, topology: Path, trajectory: Path
) -> object:
    method = getattr(backend, method_name)
    kwargs: dict[str, object] = {}
    for param_name in inspect.signature(method).parameters:
        if param_name == "topology":
            kwargs["topology"] = topology
        elif param_name == "trajectory":
            kwargs["trajectory"] = trajectory
        elif param_name == "selection":
            kwargs["selection"] = "protein and name CA"
    return method(**kwargs)


def _assert_backend_result_lengths_are_nm(result: object) -> None:
    for field in dataclasses.fields(result):
        if not field.name.endswith("_nm"):
            continue
        values = getattr(result, field.name)
        if isinstance(values, (int, float)):
            peak = abs(float(values))
        elif isinstance(values, list) and values:
            peak = max(abs(value) for value in values)
        else:
            raise AssertionError(f"{field.name} is not a numeric *_nm value: {values!r}")
        assert peak < NM_MAGNITUDE_UPPER_BOUND, (
            f"{field.name} peak {peak} looks like angstroms, not nm"
        )


def test_metric_self_certifies_unit_via_derived_units_property() -> None:
    from gmx_agent.core.skill import Metric, SkillResult, SkillStatus

    result = SkillResult(
        skill="probe",
        status=SkillStatus.OK,
        metrics={"rmsd_mean": Metric(0.5, unit="nm")},
    )
    assert result.units == {"rmsd_mean": "nm"}


def test_every_demo_capable_skill_reports_nm_for_float_length_metrics(
    tmp_path: Path,
) -> None:
    ctx = _make_skill_context(tmp_path)
    demo_skills = [
        skill_cls for skill_cls in all_skills().values() if _skill_supports_demo(skill_cls)
    ]
    assert demo_skills, "expected at least one demo-capable registered skill"

    for skill_cls in demo_skills:
        params_model = skill_cls.Params
        result = skill_cls().run(ctx, params_model(demo=True))

        for metric_name, metric in result.metrics.items():
            if metric.kind is not MetricKind.FLOAT or not metric.unit:
                continue
            assert metric.unit == "nm", (
                f"{skill_cls.name}.{metric_name} must report nm, got {metric.unit!r}"
            )
            if "rmsd" in metric_name or "rmsf" in metric_name:
                assert metric.value < NM_MAGNITUDE_UPPER_BOUND


def test_every_backend_compute_method_returns_nm_normalized_lengths() -> None:
    backend = MDAnalysisBackend()
    topology, trajectory = _demo_trajectory_files()
    compute_methods = _discover_backend_compute_methods(backend)
    assert compute_methods, "expected at least one compute_* backend method"

    for method_name in compute_methods:
        result = _invoke_compute_method(backend, method_name, topology, trajectory)
        _assert_backend_result_lengths_are_nm(result)
