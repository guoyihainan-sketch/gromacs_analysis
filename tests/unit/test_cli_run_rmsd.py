"""CLI process-boundary seam for `gmxa run rmsd`, via Typer's CliRunner."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from gmx_agent.cli.main import app

runner = CliRunner()


@pytest.fixture(autouse=True)
def _run_root_under_tmp_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # Every test here invokes `gmxa run rmsd`, which now creates a run
    # directory. Without this, ticket 04's run directories would land under
    # the repo's own cwd every time the test suite runs.
    monkeypatch.setenv("GMXA_RUN_ROOT", str(tmp_path / "runs"))


def test_root_set_lang_zh_localises_run_output() -> None:
    result = runner.invoke(app, ["--set", "lang=zh", "run", "rmsd", "--demo"])

    assert result.exit_code == 0, result.output
    assert "运行目录：" in result.stdout
    assert "run directory:" not in result.stdout


def test_run_rmsd_demo_reports_requested_and_resolved_backend() -> None:
    result = runner.invoke(app, ["run", "rmsd", "--demo", "--backend", "mdanalysis"])

    assert result.exit_code == 0, result.output
    assert "requested backend: mdanalysis" in result.stdout
    assert "using mdanalysis" in result.stdout


def test_run_rmsd_workers_reaches_compute_rmsd(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend

    seen: dict[str, int | None] = {}
    original = MDAnalysisBackend.compute_rmsd

    def spy(
        self: MDAnalysisBackend,
        *args: object,
        n_workers: int | None = None,
        **kwargs: object,
    ) -> object:
        seen["n_workers"] = n_workers
        return original(self, *args, n_workers=n_workers, **kwargs)

    monkeypatch.setattr(MDAnalysisBackend, "compute_rmsd", spy)
    result = runner.invoke(app, ["run", "rmsd", "--demo", "--workers", "3"])

    assert result.exit_code == 0, result.output
    assert seen["n_workers"] == 3


def test_run_rmsd_demo_exits_zero_and_prints_summary_statistics() -> None:
    result = runner.invoke(app, ["run", "rmsd", "--demo"])

    assert result.exit_code == 0
    assert "rmsd_mean" in result.stdout
    assert "rmsd_max" in result.stdout
    assert "rmsd_min" in result.stdout
    assert "rmsd_std" in result.stdout
    assert "n_frames" in result.stdout
    assert "converged" in result.stdout
    assert "Traceback" not in result.output


def test_run_help_lists_the_rmsd_subcommand() -> None:
    result = runner.invoke(app, ["run", "--help"])

    assert result.exit_code == 0
    assert "rmsd" in result.stdout


def test_run_rmsd_nonexistent_trajectory_path_gives_actionable_message_no_traceback(
    tmp_path: Path,
) -> None:
    result = runner.invoke(
        app,
        [
            "run",
            "rmsd",
            "--trajectory",
            str(tmp_path / "missing.xtc"),
            "--topology",
            str(tmp_path / "missing.psf"),
        ],
    )

    assert result.exit_code != 0
    assert "not found" in result.output
    assert "trace_id" in result.output
    assert "Traceback" not in result.output


def test_run_rmsd_bad_selection_syntax_is_actionable_user_error_with_trace_id() -> None:
    # An unparsable MDAnalysis selection string surfaces as
    # MDAnalysis.exceptions.SelectionError. The backend boundary
    # (mdanalysis_backend.py) translates this to UserInputError -- a mistyped
    # --selection is the user's fault, not a framework invariant violation --
    # while classify() itself stays free of MDAnalysis-specific knowledge.
    bad_selection = "totally not valid @@@ syntax((("

    result = runner.invoke(app, ["run", "rmsd", "--demo", "--selection", bad_selection])

    assert result.exit_code != 0
    assert "trace_id" in result.output
    assert "--selection" in result.output  # actionable: tells the user what to fix
    assert "Traceback" not in result.output


def test_run_rmsd_shows_traceback_only_with_verbose_before_the_subcommand() -> None:
    bad_selection = "totally not valid @@@ syntax((("

    result = runner.invoke(
        app, ["--verbose", "run", "rmsd", "--demo", "--selection", bad_selection]
    )

    assert result.exit_code != 0
    assert "Traceback" in result.output


def test_run_rmsd_verbose_after_subcommand_is_root_only() -> None:
    # --verbose lives on the root callback: `gmxa --verbose run ...`.
    result = runner.invoke(app, ["run", "rmsd", "--demo", "--verbose"])

    assert result.exit_code != 0
    assert "no such option" in result.output.lower()


def test_bad_settings_env_var_fails_with_prose_and_trace_id_no_traceback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # load_settings() itself is constructed in the root callback, before
    # configure_logging() runs -- a failure here must still get the same
    # one-line-prose-plus-trace-id treatment as any other error, even though
    # no logger exists yet to report it through.
    monkeypatch.setenv("GMXA_LOG_LEVEL", "NOT_A_LEVEL")

    result = runner.invoke(app, ["run", "rmsd", "--demo"])

    assert result.exit_code != 0
    assert "trace_id" in result.output
    assert "Traceback" not in result.output


def test_bad_settings_env_var_message_names_the_env_var_with_no_pydantic_internals(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Guards against regressing to pydantic's raw ValidationError dump: the
    # user must see the *environment variable* they set (not the internal
    # field name `log_level`), and never pydantic's error-code URL or
    # type=/input_type= debug noise, all on a single line.
    monkeypatch.setenv("GMXA_LOG_LEVEL", "NOT_A_LEVEL")

    result = runner.invoke(app, ["run", "rmsd", "--demo"])

    assert result.exit_code != 0
    stderr_lines = [line for line in result.output.splitlines() if line.strip()]
    assert len(stderr_lines) == 1
    assert "GMXA_LOG_LEVEL" in result.output
    assert "NOT_A_LEVEL" in result.output
    assert "input_type=" not in result.output
    assert "errors.pydantic.dev" not in result.output


def test_root_set_gmx_timeout_reaches_run_gmx_command(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`gmxa --set gmx_timeout_s=...` must reach the gmx subprocess timeout."""
    from gmx_agent.backends.gmx_subprocess import GmxCommandResult

    captured: dict[str, object] = {}

    def fake_run(
        args: list[str],
        *,
        stdin: str | None = None,
        timeout_s: int | None = None,
        capture_max_bytes: int | None = None,
        cwd: str | None = None,
        settings: object = None,
    ) -> GmxCommandResult:
        captured["timeout_s"] = timeout_s
        out_xvg = Path(args[args.index("-o") + 1])
        out_xvg.write_text("0.0 0.1\n1.0 0.2\n")
        return GmxCommandResult(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("gmx_agent.backends.resolution.probe_gmx_available", lambda: True)
    monkeypatch.setattr(
        "gmx_agent.backends.gmx_backend.load_index_groups",
        lambda topology: {"Protein": 1, "Backbone": 2, "C-alpha": 3},
    )
    monkeypatch.setattr("gmx_agent.backends.gmx_backend.run_gmx_command", fake_run)

    result = runner.invoke(
        app,
        ["--set", "gmx_timeout_s=120", "run", "rmsd", "--demo", "--backend", "gmx"],
    )

    assert result.exit_code == 0, result.output
    assert captured["timeout_s"] == 120


def test_run_updates_spinner_with_each_skill_name(monkeypatch: pytest.MonkeyPatch) -> None:
    updates: list[str] = []

    class FakeStatus:
        def __enter__(self) -> object:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def update(self, message: str) -> None:
            updates.append(message)

    class FakeConsole:
        def status(self, message: str) -> FakeStatus:
            updates.append(message)
            return FakeStatus()

    monkeypatch.setattr("gmx_agent.cli.run_execute._status_spinner_enabled", lambda _fmt: True)
    monkeypatch.setattr("gmx_agent.cli.run_execute._status_console", lambda _fmt: FakeConsole())

    result = runner.invoke(app, ["run", "rmsd", "--demo"])

    assert result.exit_code == 0, result.output
    assert any("rmsd" in message for message in updates)
