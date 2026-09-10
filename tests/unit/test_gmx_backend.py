"""GmxBackend command assembly and subprocess seams (ticket 10)."""

from __future__ import annotations

from pathlib import Path

import pytest

from gmx_agent.backends.gmx_backend import GmxBackend
from gmx_agent.backends.gmx_subprocess import GmxCommandResult
from gmx_agent.core.errors import BackendError, UserInputError

_FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "gmx"


def test_compute_rmsd_builds_argv_without_ntomp_and_with_group_stdin(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """`gmx rms` is a legacy analysis tool; `-ntomp` is an mdrun option and a
    real GROMACS build rejects it with "Unknown command-line option". The
    previous version of this test asserted `-ntomp` was present, which kept
    the bug alive. Thread control belongs in the environment (OMP_NUM_THREADS).
    """
    # load_index_groups reads a sibling .ndx next to the topology path.
    top = tmp_path / "system.tpr"
    top.write_text("stub")
    ndx = tmp_path / "system.ndx"
    ndx.write_text(_FIXTURES.joinpath("sample.ndx").read_text())
    traj = tmp_path / "traj.xtc"
    traj.write_text("stub")

    captured: dict[str, object] = {}

    def fake_run(
        args: list[str],
        *,
        stdin: str,
        timeout_s: float | None = None,
        capture_max_bytes: int | None = None,
        cwd: Path | None = None,
    ) -> GmxCommandResult:
        captured["args"] = args
        captured["stdin"] = stdin
        out_xvg = Path(args[args.index("-o") + 1])
        out_xvg.write_text("0.0 0.1\n1.0 0.2\n")
        return GmxCommandResult(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("gmx_agent.backends.gmx_backend.run_gmx_command", fake_run)

    backend = GmxBackend()
    result = backend.compute_rmsd(
        topology=top,
        trajectory=traj,
        selection="protein and name CA",
        frame_parallel=True,
        n_workers=4,
    )

    args = captured["args"]
    assert args[0] == "rms"
    assert "-ntomp" not in args
    # `gmx rms` mass-weights by default; the MDAnalysis backend was changed to
    # match, so nothing here may turn it off.
    assert "-mw" not in args
    assert args[args.index("-xvg") + 1] == "none"
    assert captured["stdin"] == "2\n2\n"  # C-alpha #2 for both fit and rmsd
    assert result.rmsd_nm == [0.1, 0.2]


def test_compute_rmsd_rejects_nonzero_ref_frame(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """gmx rms always fits against -s; it cannot pull a trajectory frame."""
    top = tmp_path / "system.tpr"
    top.write_text("stub")
    ndx = tmp_path / "system.ndx"
    ndx.write_text(_FIXTURES.joinpath("sample.ndx").read_text())
    traj = tmp_path / "traj.xtc"
    traj.write_text("stub")

    def fake_run(
        args: list[str],
        *,
        stdin: str,
        timeout_s: float | None = None,
        capture_max_bytes: int | None = None,
        cwd: Path | None = None,
    ) -> GmxCommandResult:
        Path(args[args.index("-o") + 1]).write_text("0.0 0.1\n")
        return GmxCommandResult(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("gmx_agent.backends.gmx_backend.run_gmx_command", fake_run)

    with pytest.raises(UserInputError, match="ref.frame|-s"):
        GmxBackend().compute_rmsd(
            topology=top,
            trajectory=traj,
            selection="protein and name CA",
            ref_frame=1,
        )


# Independent literal: return value of
# approximate_selection_warning("protein and name CA").
_DEFAULT_CA_SELECTION_WARNING = (
    "gmx backend uses approximate index-group mapping for selection "
    "'protein and name CA': boolean operators cannot be translated to preset "
    "index groups; the GROMACS 'C-alpha' index group may include non-protein "
    "CA atoms. Results may differ from the MDAnalysis backend."
)


def test_compute_rmsd_surfaces_approximate_selection_warning(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    top = tmp_path / "system.tpr"
    top.write_text("stub")
    ndx = tmp_path / "system.ndx"
    ndx.write_text(_FIXTURES.joinpath("sample.ndx").read_text())
    traj = tmp_path / "traj.xtc"
    traj.write_text("stub")

    def fake_run(
        args: list[str],
        *,
        stdin: str,
        timeout_s: float | None = None,
        capture_max_bytes: int | None = None,
        cwd: Path | None = None,
    ) -> GmxCommandResult:
        Path(args[args.index("-o") + 1]).write_text("0.0 0.1\n1.0 0.2\n")
        return GmxCommandResult(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("gmx_agent.backends.gmx_backend.run_gmx_command", fake_run)

    result = GmxBackend().compute_rmsd(
        topology=top,
        trajectory=traj,
        selection="protein and name CA",
    )

    assert _DEFAULT_CA_SELECTION_WARNING in result.warnings


def test_compute_rmsd_passes_sibling_ndx_as_n_flag(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Group numbers came from this .ndx; without `-n` gmx rms answers
    prompts against its default index and can pick the wrong atoms.
    """
    top = tmp_path / "system.tpr"
    top.write_text("stub")
    ndx = tmp_path / "system.ndx"
    ndx.write_text(_FIXTURES.joinpath("sample.ndx").read_text())
    traj = tmp_path / "traj.xtc"
    traj.write_text("stub")

    captured: dict[str, object] = {}

    def fake_run(
        args: list[str],
        *,
        stdin: str,
        timeout_s: float | None = None,
        capture_max_bytes: int | None = None,
        cwd: Path | None = None,
    ) -> GmxCommandResult:
        captured["args"] = args
        Path(args[args.index("-o") + 1]).write_text("0.0 0.1\n")
        return GmxCommandResult(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("gmx_agent.backends.gmx_backend.run_gmx_command", fake_run)

    GmxBackend().compute_rmsd(
        topology=top,
        trajectory=traj,
        selection="protein and name CA",
    )

    args = captured["args"]
    assert isinstance(args, list)
    assert "-n" in args
    assert args[args.index("-n") + 1] == str(ndx)


def test_compute_rmsd_unknown_group_raises_user_input_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    top = tmp_path / "system.tpr"
    top.write_text("stub")
    ndx = tmp_path / "system.ndx"
    ndx.write_text("[ Protein ]\n 1\n")
    traj = tmp_path / "traj.xtc"
    traj.write_text("stub")

    backend = GmxBackend()
    with pytest.raises(UserInputError, match="Available groups"):
        backend.compute_rmsd(
            topology=top,
            trajectory=traj,
            selection="protein and name CA",
        )


def test_compute_rmsf_requests_least_squares_fit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Without -fit, `gmx rmsf` reports rigid-body motion as flexibility --
    a different quantity from the MDAnalysis backend's superposed RMSF.
    """
    top = tmp_path / "system.tpr"
    top.write_text("stub")
    ndx = tmp_path / "system.ndx"
    ndx.write_text(_FIXTURES.joinpath("sample.ndx").read_text())
    traj = tmp_path / "traj.xtc"
    traj.write_text("stub")

    captured: dict[str, object] = {}

    def fake_run(
        args: list[str],
        *,
        stdin: str,
        timeout_s: float | None = None,
        capture_max_bytes: int | None = None,
        cwd: Path | None = None,
    ) -> GmxCommandResult:
        captured["args"] = args
        Path(args[args.index("-o") + 1]).write_text("1 0.11\n")
        return GmxCommandResult(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("gmx_agent.backends.gmx_backend.run_gmx_command", fake_run)

    GmxBackend().compute_rmsf(topology=top, trajectory=traj, selection="protein")

    assert "-fit" in captured["args"]


def test_compute_rmsf_passes_sibling_ndx_as_n_flag(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    top = tmp_path / "system.tpr"
    top.write_text("stub")
    ndx = tmp_path / "system.ndx"
    ndx.write_text(_FIXTURES.joinpath("sample.ndx").read_text())
    traj = tmp_path / "traj.xtc"
    traj.write_text("stub")

    captured: dict[str, object] = {}

    def fake_run(
        args: list[str],
        *,
        stdin: str,
        timeout_s: float | None = None,
        capture_max_bytes: int | None = None,
        cwd: Path | None = None,
    ) -> GmxCommandResult:
        captured["args"] = args
        Path(args[args.index("-o") + 1]).write_text("1 0.11\n")
        return GmxCommandResult(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("gmx_agent.backends.gmx_backend.run_gmx_command", fake_run)

    GmxBackend().compute_rmsf(topology=top, trajectory=traj, selection="protein")

    args = captured["args"]
    assert isinstance(args, list)
    assert "-n" in args
    assert args[args.index("-n") + 1] == str(ndx)


def test_compute_rmsf_parses_residue_column(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    top = tmp_path / "system.tpr"
    top.write_text("stub")
    ndx = tmp_path / "system.ndx"
    ndx.write_text(_FIXTURES.joinpath("sample.ndx").read_text())
    traj = tmp_path / "traj.xtc"
    traj.write_text("stub")

    def fake_run(
        args: list[str],
        *,
        stdin: str,
        timeout_s: float | None = None,
        capture_max_bytes: int | None = None,
        cwd: Path | None = None,
    ) -> GmxCommandResult:
        out_xvg = Path(args[args.index("-o") + 1])
        out_xvg.write_text("1 0.11\n2 0.22\n")
        return GmxCommandResult(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("gmx_agent.backends.gmx_backend.run_gmx_command", fake_run)

    backend = GmxBackend()
    result = backend.compute_rmsf(topology=top, trajectory=traj, selection="protein")
    assert result.resids == [1, 2]
    assert result.rmsf_nm == [0.11, 0.22]


def test_compute_rmsf_surfaces_approximate_selection_warning(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    top = tmp_path / "system.tpr"
    top.write_text("stub")
    ndx = tmp_path / "system.ndx"
    ndx.write_text(_FIXTURES.joinpath("sample.ndx").read_text())
    traj = tmp_path / "traj.xtc"
    traj.write_text("stub")

    def fake_run(
        args: list[str],
        *,
        stdin: str,
        timeout_s: float | None = None,
        capture_max_bytes: int | None = None,
        cwd: Path | None = None,
    ) -> GmxCommandResult:
        Path(args[args.index("-o") + 1]).write_text("1 0.11\n")
        return GmxCommandResult(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("gmx_agent.backends.gmx_backend.run_gmx_command", fake_run)

    result = GmxBackend().compute_rmsf(
        topology=top,
        trajectory=traj,
        selection="protein and name CA",
    )

    assert _DEFAULT_CA_SELECTION_WARNING in result.warnings


def test_unimplemented_capabilities_raise_backend_error(tmp_path: Path) -> None:
    backend = GmxBackend()
    top = tmp_path / "t"
    top.write_text("x")
    with pytest.raises(BackendError, match="hydrogen-bond"):
        backend.compute_hbonds(topology=top, trajectory=top)
    with pytest.raises(BackendError, match="radius of gyration"):
        backend.compute_gyrate(topology=top, trajectory=top, selection="protein")
