"""Every skill that opts out of frame-parallel must warn when it is requested."""

from __future__ import annotations

from pathlib import Path

import pytest

from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend
from gmx_agent.config.settings import Settings
from gmx_agent.core.artifact import ArtifactStore
from gmx_agent.core.skill import SkillContext
from gmx_agent.skills.fel.skill import FelParams, FelSkill
from gmx_agent.skills.pca import PcaParams, PcaSkill
from gmx_agent.skills.registry import all_skills, get_skill

pytest.importorskip("MDAnalysisTests")


def _ctx(tmp_path: Path, *, frame_parallel: bool) -> SkillContext:
    return SkillContext(
        backend=MDAnalysisBackend(),
        settings=Settings(),
        trace_id="test-trace",
        run_dir=tmp_path,
        artifacts=ArtifactStore(),
        frame_parallel=frame_parallel,
    )


def _unsupported_skill_names() -> list[str]:
    return sorted(name for name in all_skills() if not get_skill(name).supports_frame_parallel)


@pytest.mark.parametrize("skill_name", _unsupported_skill_names())
def test_frame_parallel_opt_out_emits_a_warning(skill_name: str, tmp_path: Path) -> None:
    skill_cls = get_skill(skill_name)
    ctx = _ctx(tmp_path, frame_parallel=True)
    if skill_name == "fel":
        PcaSkill().run(ctx, PcaParams(demo=True))
        result = FelSkill().run(ctx, FelParams(demo=True))
    else:
        result = skill_cls().run(ctx, skill_cls.Params(demo=True))

    assert result.warnings, (
        f"{skill_name} sets supports_frame_parallel=False but produced no "
        "warning when ctx.frame_parallel=True"
    )
    assert any(
        "frame" in warning.lower() and "parallel" in warning.lower() for warning in result.warnings
    )
