"""Cache and --resume seam: the run directory is the only cache (FR-ART-3/4).

Assertions use cache-hit flags and a backend spy, not wall-clock thresholds:
`rmsd --demo` on 98 frames is ~0.1s, so a timing assertion would flake.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend
from gmx_agent.cli.main import app

pytest.importorskip("MDAnalysisTests")

runner = CliRunner()


@pytest.fixture(autouse=True)
def _run_root_under_tmp_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GMXA_RUN_ROOT", str(tmp_path / "runs"))


def _single_run_directory(run_root: Path) -> Path:
    children = [p for p in run_root.iterdir() if p.is_dir()]
    assert len(children) == 1
    return children[0]


def _spy_compute_rmsd(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    calls: list[int] = []
    original = MDAnalysisBackend.compute_rmsd

    def _wrapped(self: MDAnalysisBackend, *args: object, **kwargs: object) -> object:
        calls.append(1)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(MDAnalysisBackend, "compute_rmsd", _wrapped)
    return calls


def test_resume_corrupt_duration_uses_resume_metadata_message(tmp_path: Path) -> None:
    first = runner.invoke(app, ["run", "rmsd", "--demo"])
    assert first.exit_code == 0, first.output
    run_dir = _single_run_directory(tmp_path / "runs")
    trace_path = run_dir / "trace.json"
    payload = json.loads(trace_path.read_text())
    payload["steps"][0]["duration_s"] = "abc"
    trace_path.write_text(json.dumps(payload))

    second = runner.invoke(app, ["run", "rmsd", "--demo", "--resume", str(run_dir)])

    assert second.exit_code == 1
    assert "not complete enough to use with --resume" in second.output
    assert "trace.json" in second.output


def test_resume_same_command_marks_step_skipped_cache_hit_without_recompute(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _spy_compute_rmsd(monkeypatch)

    first = runner.invoke(app, ["run", "rmsd", "--demo"])
    assert first.exit_code == 0
    run_dir = _single_run_directory(tmp_path / "runs")
    first_trace = json.loads((run_dir / "trace.json").read_text())
    first_trace_id = first_trace["trace_id"]
    assert first_trace["steps"][0]["cache_hit"] is False
    assert first_trace["steps"][0]["fingerprint"]

    second = runner.invoke(app, ["run", "rmsd", "--demo", "--resume", str(run_dir)])
    assert second.exit_code == 0
    assert "cache hit" in second.stdout
    assert "0.437884" in second.stdout
    assert "0.683341" in second.stdout
    assert "0.000000" in second.stdout
    assert "0.203347" in second.stdout
    assert "98" in second.stdout
    assert "converged: no" in second.stdout

    assert calls == [1]
    assert _single_run_directory(tmp_path / "runs") == run_dir

    second_trace = json.loads((run_dir / "trace.json").read_text())
    step = second_trace["steps"][0]
    assert step["status"] == "skipped"
    assert step["cache_hit"] is True
    assert step["duration_s"] == 0.0
    assert step["fingerprint"] == first_trace["steps"][0]["fingerprint"]
    assert second_trace["trace_id"] != first_trace_id
    assert second_trace["resumed_from"] == first_trace_id
    assert second_trace["trace_id"] != first_trace_id

    manifest = json.loads((run_dir / "manifest.json").read_text())
    plan = json.loads((run_dir / "plan.json").read_text())
    report = (run_dir / "report.md").read_text()
    assert manifest["trace_id"] == second_trace["trace_id"]
    assert plan["trace_id"] == second_trace["trace_id"]
    assert second_trace["trace_id"] in report


def test_resume_recomputes_only_when_params_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _spy_compute_rmsd(monkeypatch)

    first = runner.invoke(app, ["run", "rmsd", "--demo"])
    assert first.exit_code == 0
    run_dir = _single_run_directory(tmp_path / "runs")
    first_fp = json.loads((run_dir / "trace.json").read_text())["steps"][0]["fingerprint"]

    second = runner.invoke(
        app,
        ["run", "rmsd", "--demo", "--resume", str(run_dir), "--selection", "backbone"],
    )
    assert second.exit_code == 0
    assert "cache hit" not in second.stdout
    assert calls == [1, 1]

    second_trace = json.loads((run_dir / "trace.json").read_text())
    step = second_trace["steps"][0]
    assert step["status"] == "ok"
    assert step["cache_hit"] is False
    assert step["fingerprint"] != first_fp


def test_resume_recomputes_when_trajectory_identity_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from MDAnalysis.tests.datafiles import DCD, PSF

    calls = _spy_compute_rmsd(monkeypatch)
    topology = tmp_path / "adk.psf"
    trajectory = tmp_path / "adk.dcd"
    shutil.copy(PSF, topology)
    shutil.copy(DCD, trajectory)

    first = runner.invoke(
        app,
        ["run", "rmsd", "--topology", str(topology), "--trajectory", str(trajectory)],
    )
    assert first.exit_code == 0
    run_dir = _single_run_directory(tmp_path / "runs")
    first_fp = json.loads((run_dir / "trace.json").read_text())["steps"][0]["fingerprint"]

    previous_mtime = trajectory.stat().st_mtime_ns
    trajectory.touch()
    if trajectory.stat().st_mtime_ns == previous_mtime:
        trajectory.write_bytes(trajectory.read_bytes())

    second = runner.invoke(
        app,
        [
            "run",
            "rmsd",
            "--topology",
            str(topology),
            "--trajectory",
            str(trajectory),
            "--resume",
            str(run_dir),
        ],
    )
    assert second.exit_code == 0
    assert "cache hit" not in second.stdout
    assert calls == [1, 1]
    second_fp = json.loads((run_dir / "trace.json").read_text())["steps"][0]["fingerprint"]
    assert second_fp != first_fp


def test_strict_hash_fingerprint_differs_from_default_and_does_not_reuse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _spy_compute_rmsd(monkeypatch)

    first = runner.invoke(app, ["run", "rmsd", "--demo"])
    assert first.exit_code == 0
    run_dir = _single_run_directory(tmp_path / "runs")
    default_fp = json.loads((run_dir / "trace.json").read_text())["steps"][0]["fingerprint"]

    second = runner.invoke(
        app, ["run", "rmsd", "--demo", "--resume", str(run_dir), "--strict-hash"]
    )
    assert second.exit_code == 0
    assert "cache hit" not in second.stdout
    assert calls == [1, 1]

    second_trace = json.loads((run_dir / "trace.json").read_text())
    assert second_trace["steps"][0]["fingerprint"] != default_fp
    assert second_trace["steps"][0]["cache_hit"] is False

    third = runner.invoke(app, ["run", "rmsd", "--demo", "--resume", str(run_dir), "--strict-hash"])
    assert third.exit_code == 0
    assert "cache hit" in third.stdout
    assert calls == [1, 1]


def test_resume_rmsf_text_metric_survives_round_trip_without_crashing(tmp_path: Path) -> None:
    """FR-ART-3 cache-hit path for a skill with a TEXT metric (`flexible_regions`,
    prose, not a number): `_metric_value` used to `float()` every stored metric
    unconditionally and crash rebuilding this one on `--resume`.
    """
    first = runner.invoke(app, ["run", "rmsf", "--demo"])
    assert first.exit_code == 0, first.output
    run_dir = _single_run_directory(tmp_path / "runs")
    first_flexible_regions = [
        line for line in first.stdout.splitlines() if "flexible_regions" in line
    ][0]

    second = runner.invoke(app, ["run", "rmsf", "--demo", "--resume", str(run_dir)])
    assert second.exit_code == 0, second.output
    assert "Traceback" not in second.output
    assert "cache hit" in second.stdout
    second_flexible_regions = [
        line for line in second.stdout.splitlines() if "flexible_regions" in line
    ][0]
    assert second_flexible_regions == first_flexible_regions

    second_trace = json.loads((run_dir / "trace.json").read_text())
    assert second_trace["steps"][0]["cache_hit"] is True


def test_resume_hbond_text_metric_survives_round_trip_without_crashing(tmp_path: Path) -> None:
    """Same seam as above for hbond's `top_pairs` TEXT metric."""
    first = runner.invoke(app, ["run", "hbond", "--demo"])
    assert first.exit_code == 0, first.output
    run_dir = _single_run_directory(tmp_path / "runs")
    first_top_pairs = [line for line in first.stdout.splitlines() if "top_pairs" in line][0]

    second = runner.invoke(app, ["run", "hbond", "--demo", "--resume", str(run_dir)])
    assert second.exit_code == 0, second.output
    assert "Traceback" not in second.output
    assert "cache hit" in second.stdout
    second_top_pairs = [line for line in second.stdout.splitlines() if "top_pairs" in line][0]
    assert second_top_pairs == first_top_pairs

    second_trace = json.loads((run_dir / "trace.json").read_text())
    assert second_trace["steps"][0]["cache_hit"] is True


def test_resume_missing_directory_does_not_create_a_run_dir(tmp_path: Path) -> None:
    missing = tmp_path / "no-such-run"
    result = runner.invoke(app, ["run", "rmsd", "--demo", "--resume", str(missing)])
    assert result.exit_code != 0
    assert "not an existing directory" in result.output
    run_root = tmp_path / "runs"
    assert not run_root.exists() or list(run_root.iterdir()) == []
