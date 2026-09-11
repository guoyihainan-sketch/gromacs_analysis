"""Shared `run()` template for trajectory-backed analysis skills."""

from __future__ import annotations

import time
from abc import abstractmethod
from collections.abc import Sequence
from pathlib import Path
from typing import Any, ClassVar

from matplotlib.figure import Figure

from gmx_agent.core.artifact import (
    Artifact,
    InputFile,
    write_csv_artifact,
    write_figure_artifact,
    write_json_artifact,
)
from gmx_agent.core.skill import (
    Metric,
    ParamsT,
    PbcCheckInputs,
    Skill,
    SkillContext,
    SkillResult,
    SkillStatus,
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

    def emit_json(
        self,
        ctx: SkillContext,
        *,
        payload: dict[str, Any],
        filename: str,
        kind: str = "timeseries",
        units: str | None = None,
        meta: dict[str, Any] | None = None,
    ) -> Artifact:
        return write_json_artifact(
            ctx.run_dir,
            kind=kind,
            producer=self.name,
            relative_path=self._artifact_path(filename),
            payload=payload,
            units=units,
            meta=meta,
        )

    def emit_table(
        self,
        ctx: SkillContext,
        *,
        header: Sequence[str],
        rows: Sequence[Sequence[Any]],
        filename: str,
        kind: str = "table",
        units: str | None = None,
        meta: dict[str, Any] | None = None,
    ) -> Artifact:
        return write_csv_artifact(
            ctx.run_dir,
            kind=kind,
            producer=self.name,
            relative_path=self._artifact_path(filename),
            header=list(header),
            rows=rows,
            units=units,
            meta=meta,
        )

    def emit_plot(
        self,
        ctx: SkillContext,
        *,
        figure: Figure,
        filename: str,
        kind: str = "plot",
        units: str | None = None,
        meta: dict[str, Any] | None = None,
    ) -> Artifact:
        return write_figure_artifact(
            ctx.run_dir,
            kind=kind,
            producer=self.name,
            relative_path=self._artifact_path(filename),
            figure=figure,
            units=units,
            meta=meta,
        )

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
