"""Timeseries emit seam: a failed plot must not leave a half-written bundle."""

from pathlib import Path

import pytest

from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend
from gmx_agent.config.settings import Settings
from gmx_agent.core.artifact import ArtifactStore
from gmx_agent.core.skill import SkillContext
from gmx_agent.skills.rmsd.skill import RmsdSkill


def _ctx(tmp_path: Path) -> SkillContext:
    return SkillContext(
        backend=MDAnalysisBackend(),
        settings=Settings(),
        trace_id="test-trace",
        run_dir=tmp_path,
        artifacts=ArtifactStore(),
    )


def test_plot_fn_failure_leaves_no_json_csv_or_png(tmp_path: Path) -> None:
    def boom() -> object:
        raise RuntimeError("matplotlib failed")

    with pytest.raises(RuntimeError, match="matplotlib failed"):
        RmsdSkill()._emit_timeseries_bundle(
            _ctx(tmp_path),
            payload={"values": [1.0]},
            csv_header=["frame_index", "value"],
            rows=[[0, 1.0]],
            plot_fn=boom,
            json_filename="series.json",
        )

    leftover = [path for path in tmp_path.rglob("*") if path.is_file()]
    assert leftover == []
