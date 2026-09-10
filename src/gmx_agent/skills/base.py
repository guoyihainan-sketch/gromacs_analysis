"""Shared `run()` template for trajectory-backed analysis skills."""

from __future__ import annotations

import time
from abc import abstractmethod
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, ClassVar

from gmx_agent.core.artifact import (
    Artifact,
    InputFile,
    write_csv_artifact,
    write_figure_artifact,
    write_json_artifact,
)
from gmx_agent.core.errors import InternalError
from gmx_agent.core.skill import (
    Metric,
    MetricKind,
    ParamsT,
    PbcCheckInputs,
    Skill,
    SkillContext,
    SkillResult,
    SkillStatus,
    summary_metrics,
)
from gmx_agent.skills.params import (
    TrajectoryInputParams,
    describe_trajectory_inputs,
    pbc_check_trajectory_inputs,
)


class TrajectorySkill(Skill[ParamsT]):
    frame_parallel_unsupported_reason: ClassVar[str | None] = None

    def describe_inputs(self, params: ParamsT, *, strict_hash: bool = False) -> list[InputFile]:
        if not isinstance(params, TrajectoryInputParams):
            return []
        return describe_trajectory_inputs(params, strict_hash=strict_hash)

    def pbc_check_inputs(self, params: ParamsT) -> PbcCheckInputs | None:
        if not isinstance(params, TrajectoryInputParams):
            return None
        selection = getattr(params, "selection", None)
        if selection is not None:
            return pbc_check_trajectory_inputs(params, selection=selection)
        return pbc_check_trajectory_inputs(params)

    def _artifact_path(self, filename: str) -> Path:
        return Path("artifacts") / self.name / filename

    def _emit_timeseries_bundle(
        self,
        ctx: SkillContext,
        *,
        payload: dict[str, Any],
        csv_header: Sequence[str],
        rows: Sequence[Sequence[Any]],
        plot_fn: Callable[[], Any],
        metrics_prefix: str | None = None,
        unit: str | None = None,
        json_kind: str = "timeseries",
        json_filename: str,
        csv_filename: str | None = None,
        plot_filename: str | None = None,
        json_meta: dict[str, Any] | None = None,
        csv_meta: dict[str, Any] | None = None,
        plot_meta: dict[str, Any] | None = None,
        json_units: str | None = None,
        csv_units: str | None = None,
        plot_units: str | None = None,
        series: Sequence[float] | None = None,
        count_name: str | None = None,
        count_value: int | None = None,
        extra_metrics: dict[str, Metric] | None = None,
    ) -> tuple[list[Artifact], dict[str, Metric]]:
        stem = json_filename.rsplit(".", 1)[0]
        csv_name = csv_filename if csv_filename is not None else f"{stem}.csv"
        plot_name = plot_filename if plot_filename is not None else f"{stem}.png"
        # Validate the series before any write so an empty selection/trajectory
        # cannot leave a half-emitted artifact set on disk.
        metrics: dict[str, Metric] = {}
        if metrics_prefix is not None:
            if series is None:
                raise InternalError("metrics_prefix requires series")
            metrics.update(summary_metrics(metrics_prefix, series, unit=unit or ""))
        if count_name is not None:
            if count_value is None:
                raise InternalError("count_name requires count_value")
            metrics[count_name] = Metric(float(count_value), kind=MetricKind.COUNT)
        if extra_metrics:
            metrics.update(extra_metrics)
        # Evaluate the figure before any write so a matplotlib failure cannot
        # leave a JSON/CSV pair that was never registered as artifacts.
        figure = plot_fn()
        artifacts = [
            write_json_artifact(
                ctx.run_dir,
                kind=json_kind,
                producer=self.name,
                relative_path=self._artifact_path(json_filename),
                payload=payload,
                units=json_units,
                meta=json_meta,
            ),
            write_csv_artifact(
                ctx.run_dir,
                kind="table",
                producer=self.name,
                relative_path=self._artifact_path(csv_name),
                header=list(csv_header),
                rows=rows,
                units=csv_units,
                meta=csv_meta,
            ),
            write_figure_artifact(
                ctx.run_dir,
                kind="plot",
                producer=self.name,
                relative_path=self._artifact_path(plot_name),
                figure=figure,
                units=plot_units,
                meta=plot_meta,
            ),
        ]
        return artifacts, metrics

    def _emit(self, ctx: SkillContext, *artifacts: Artifact) -> list[Artifact]:
        for artifact in artifacts:
            ctx.artifacts.add(artifact)
        return list(artifacts)

    def frame_parallel_warnings(self, ctx: SkillContext) -> list[str]:
        if not ctx.frame_parallel or self.supports_frame_parallel:
            return []
        reason = self.frame_parallel_unsupported_reason
        if reason is None:
            reason = (
                f"{self.name} does not support frame-level parallel execution, "
                "so this run proceeds serially."
            )
        return [reason]

    def _timed_result(
        self,
        ctx: SkillContext,
        params: ParamsT,
        start: float,
        metrics: dict[str, Metric],
        artifacts: list[Artifact],
        warnings: list[str],
    ) -> SkillResult:
        return SkillResult(
            skill=self.name,
            status=SkillStatus.OK,
            metrics=metrics,
            warnings=warnings,
            duration_s=time.monotonic() - start,
            backend_used=ctx.backend.name,
            cache_hit=False,
            artifacts=artifacts,
            input_files=self.describe_inputs(params, strict_hash=ctx.strict_hash),
        )

    @abstractmethod
    def _compute(
        self, ctx: SkillContext, params: ParamsT
    ) -> tuple[list[Artifact], dict[str, Metric], list[str]]: ...

    def run(self, ctx: SkillContext, params: ParamsT) -> SkillResult:
        start = time.monotonic()
        artifacts, metrics, extra_warnings = self._compute(ctx, params)
        warnings = [*self.frame_parallel_warnings(ctx), *extra_warnings]
        emitted = self._emit(ctx, *artifacts)
        return self._timed_result(ctx, params, start, metrics, emitted, warnings)
