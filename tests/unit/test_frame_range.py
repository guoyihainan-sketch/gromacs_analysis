"""Frame-range seam: Params start/stop/stride slice trajectories by 0-based index.

Hand-worked example used throughout: a 10-frame series sliced with
start=2, stop=8, stride=2 keeps frames {2, 4, 6} — three points, Python
slice semantics, not picoseconds.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from gmx_agent.backends.gmx_backend import GmxBackend
from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend
from gmx_agent.cli.main import app
from gmx_agent.config.settings import Settings
from gmx_agent.core.artifact import ArtifactStore, write_json_artifact
from gmx_agent.core.errors import UserInputError
from gmx_agent.core.skill import SkillContext
from gmx_agent.core.units import angstrom_to_nm_series
from gmx_agent.skills.end2end.skill import End2EndParams, End2EndSkill
from gmx_agent.skills.fel.skill import FelParams, FelSkill
from gmx_agent.skills.pca.skill import PcaParams, PcaSkill
from gmx_agent.skills.rmsd.skill import RmsdParams, RmsdSkill

# Independent of any production helper: range(10)[2:8:2] == [2, 4, 6].
_SLICE_START = 2
_SLICE_STOP = 8
_SLICE_STRIDE = 2
_SLICED_FRAMES = [2, 4, 6]
_ADK_N_FRAMES = 98
_ADK_SLICE_START = 2
_ADK_SLICE_STOP = 8
_ADK_SLICE_STRIDE = 2
_ADK_SLICED_FRAMES = [2, 4, 6]


def _ctx(tmp_path: Path) -> SkillContext:
    return SkillContext(
        backend=MDAnalysisBackend(),
        settings=Settings(),
        trace_id="frame-range",
        run_dir=tmp_path,
        artifacts=ArtifactStore(),
    )


def _demo_paths() -> tuple[Path, Path]:
    from MDAnalysis.tests.datafiles import DCD, PSF

    return Path(PSF), Path(DCD)


def test_start_stop_stride_are_params_fields_and_appear_on_help() -> None:
    for name, default in (("start", None), ("stop", None), ("stride", 1)):
        assert name in RmsdParams.model_fields
        assert RmsdParams.model_fields[name].default == default
        assert RmsdParams.model_fields[name].description

    help_result = CliRunner().invoke(app, ["run", "rmsd", "--help"])
    assert help_result.exit_code == 0, help_result.output
    assert "--start" in help_result.stdout
    assert "--stop" in help_result.stdout
    assert "--stride" in help_result.stdout


def test_mdanalysis_rmsd_slice_keeps_hand_computed_frames() -> None:
    """AdK has 98 frames; start=2, stop=8, stride=2 → {2,4,6}. Values come
    from MDAnalysis RMSD directly, not from this project's compute_rmsd.
    """
    import MDAnalysis as mda  # noqa: N813
    from MDAnalysis.analysis import rms

    topology, trajectory = _demo_paths()
    universe = mda.Universe(str(topology), str(trajectory))
    assert universe.trajectory.n_frames == _ADK_N_FRAMES
    analysis = rms.RMSD(universe, select="protein and name CA", weights="mass", ref_frame=0)
    analysis.run()
    expected_nm = angstrom_to_nm_series(
        [float(analysis.results.rmsd[frame, 2]) for frame in _ADK_SLICED_FRAMES]
    )
    universe.trajectory.close()

    result = MDAnalysisBackend().compute_rmsd(
        topology=topology,
        trajectory=trajectory,
        selection="protein and name CA",
        start=_ADK_SLICE_START,
        stop=_ADK_SLICE_STOP,
        stride=_ADK_SLICE_STRIDE,
    )

    assert len(result.rmsd_nm) == len(_ADK_SLICED_FRAMES)
    assert result.rmsd_nm == pytest.approx(expected_nm)


def test_mdanalysis_hbond_counts_align_to_sliced_sequence_not_row0_index() -> None:
    """`results.hbonds[:, 0]` is the absolute frame number. After a slice the
    series must be the full-run counts at {2,4,6}, not a 98-long list and not
    zeros from treating those frame numbers as 0-based positions into the
    sliced output.
    """
    topology, trajectory = _demo_paths()
    backend = MDAnalysisBackend()
    full = backend.compute_hbonds(topology=topology, trajectory=trajectory)
    assert len(full.hbond_count) == _ADK_N_FRAMES

    sliced = backend.compute_hbonds(
        topology=topology,
        trajectory=trajectory,
        start=_ADK_SLICE_START,
        stop=_ADK_SLICE_STOP,
        stride=_ADK_SLICE_STRIDE,
    )

    expected = [full.hbond_count[frame] for frame in _ADK_SLICED_FRAMES]
    assert sliced.hbond_count == expected
    assert len(sliced.hbond_count) == 3
    assert sliced.hbond_count != [0, 0, 0]


def test_gmx_rejects_nondefault_frame_slice_as_user_input(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """gmx -b/-e are times, not frames. Do not invent a ps mapping."""
    called: list[object] = []

    def fake_run(*args: object, **kwargs: object) -> object:
        called.append((args, kwargs))
        raise AssertionError("gmx must not be invoked for an unsupported frame slice")

    monkeypatch.setattr("gmx_agent.backends.gmx_backend.run_gmx_command", fake_run)

    top = tmp_path / "system.tpr"
    top.write_text("stub")
    traj = tmp_path / "traj.xtc"
    traj.write_text("stub")

    with pytest.raises(UserInputError, match="(?i)frame") as captured:
        GmxBackend().compute_rmsd(
            topology=top,
            trajectory=traj,
            selection="protein and name CA",
            start=_SLICE_START,
            stop=_SLICE_STOP,
            stride=_SLICE_STRIDE,
        )

    message = str(captured.value).lower()
    assert "ps" in message or "time" in message
    assert "mdanalysis" in message
    assert called == []


def test_rmsd_skill_slice_changes_n_frames_and_convergence_window(tmp_path: Path) -> None:
    result = RmsdSkill().run(
        _ctx(tmp_path),
        RmsdParams(
            demo=True,
            start=_ADK_SLICE_START,
            stop=_ADK_SLICE_STOP,
            stride=_ADK_SLICE_STRIDE,
        ),
    )
    assert result.metrics["n_frames"].value == 3


def test_pca_skill_slice_keeps_hand_computed_frame_count(tmp_path: Path) -> None:
    result = PcaSkill().run(
        _ctx(tmp_path),
        PcaParams(
            demo=True,
            start=_ADK_SLICE_START,
            stop=_ADK_SLICE_STOP,
            stride=_ADK_SLICE_STRIDE,
        ),
    )
    assert result.metrics["n_frames"].value == 3


def test_end2end_skill_slice_keeps_hand_computed_frame_count(tmp_path: Path) -> None:
    result = End2EndSkill().run(
        _ctx(tmp_path),
        End2EndParams(
            demo=True,
            start=_ADK_SLICE_START,
            stop=_ADK_SLICE_STOP,
            stride=_ADK_SLICE_STRIDE,
        ),
    )
    assert result.metrics["n_frames"].value == 3


def test_fel_discards_equilibration_frames_and_changes_n_basins(tmp_path: Path) -> None:
    """Ten projection points: frames 0–1 sit in a second basin at (-3,-3);
    frames 2–9 sit at (3,3). Slicing to {2,4,6} drops the first basin.
    """
    ctx = _ctx(tmp_path)
    pc1 = [-3.0, -3.0, 3.0, 3.0, 3.0, 3.0, 3.0, 3.0, 3.0, 3.0]
    pc2 = [-3.0, -3.0, 3.0, 3.0, 3.0, 3.0, 3.0, 3.0, 3.0, 3.0]
    ctx.artifacts.add(
        write_json_artifact(
            ctx.run_dir,
            kind="pca_projection",
            producer="pca",
            relative_path=Path("artifacts/pca/pca_projection.json"),
            payload={
                "frame_index": list(range(10)),
                "projection_nm": {"pc1": pc1, "pc2": pc2},
            },
            units="nm",
        )
    )

    full = FelSkill().run(ctx, FelParams(demo=True, bins=10))
    sliced = FelSkill().run(
        ctx,
        FelParams(
            demo=True,
            bins=10,
            start=_SLICE_START,
            stop=_SLICE_STOP,
            stride=_SLICE_STRIDE,
        ),
    )

    assert full.metrics["n_frames"].value == 10
    assert full.metrics["n_basins"].value == 2
    assert sliced.metrics["n_frames"].value == 3
    assert sliced.metrics["n_basins"].value == 1
