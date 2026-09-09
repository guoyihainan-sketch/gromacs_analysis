"""Cross-entry consistency: run / plan --from-file / chat share one execution kernel."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from typer.testing import CliRunner

from gmx_agent.cli.main import app

runner = CliRunner()


@pytest.fixture(autouse=True)
def _isolate_config_layers(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(Path, "home", lambda: home)
    for key in (
        "GMXA_LOG_LEVEL",
        "GMXA_LOG_FILE",
        "GMXA_DEFAULT_BACKEND",
        "GMXA_RUN_ROOT",
        "GMXA_LLM_BASE_URL",
        "GMXA_LLM_MODEL",
        "GMXA_LLM_PROBE_TIMEOUT_S",
    ):
        monkeypatch.delenv(key, raising=False)


def _plan_json() -> str:
    return json.dumps(
        {
            "thought": "contract rmsd",
            "trajectory": "demo.dcd",
            "topology": "demo.psf",
            "steps": [
                {
                    "skill": "rmsd",
                    "params": {"demo": True},
                    "rationale": "same skill and params as run/plan",
                }
            ],
        }
    )


def _write_plan_file(directory: Path) -> Path:
    payload = {
        "trajectory": "demo.dcd",
        "topology": "demo.psf",
        "thought": "contract rmsd",
        "steps": [
            {
                "skill": "rmsd",
                "params": {"demo": True},
                "rationale": "same skill and params as run/chat",
            }
        ],
    }
    path = directory / "plan.yaml"
    path.write_text(yaml.safe_dump(payload), encoding="utf-8")
    return path


def _single_run_directory(run_root: Path) -> Path:
    children = [path for path in run_root.iterdir() if path.is_dir()]
    assert len(children) == 1, f"expected one run dir under {run_root}, got {children}"
    return children[0]


def _load_trace(run_root: Path) -> dict[str, Any]:
    trace_path = _single_run_directory(run_root) / "trace.json"
    payload = json.loads(trace_path.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    return payload


def _comparable_steps(trace: dict[str, Any]) -> list[dict[str, Any]]:
    # Fingerprints are not compared: UserPlan always serializes trajectory/
    # topology paths that `gmxa run --demo` leaves as None, even when both
    # execute the same bundled demo files.
    comparable: list[dict[str, Any]] = []
    for step in trace["steps"]:
        comparable.append(
            {
                "skill": step["skill"],
                "status": step["status"],
                "backend": step["backend"],
                "cache_hit": step["cache_hit"],
                "warnings": list(step.get("warnings") or []),
                "metrics": step.get("metrics") or {},
                "artifact_kinds": sorted(
                    artifact["kind"] for artifact in step.get("artifacts") or []
                ),
            }
        )
    return comparable


def test_run_plan_and_chat_demo_rmsd_traces_match(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("gmx_agent.cli.chat.is_llm_available", lambda _settings: True)
    monkeypatch.setattr("gmx_agent.cli.chat.generate", lambda _prompt, **_kw: _plan_json())

    run_root = tmp_path / "via_run"
    monkeypatch.setenv("GMXA_RUN_ROOT", str(run_root))
    run_result = runner.invoke(app, ["run", "rmsd", "--demo", "--backend", "mdanalysis"])
    assert run_result.exit_code == 0, run_result.output
    run_trace = _load_trace(run_root)

    plan_root = tmp_path / "via_plan"
    monkeypatch.setenv("GMXA_RUN_ROOT", str(plan_root))
    plan_path = _write_plan_file(tmp_path)
    plan_result = runner.invoke(
        app, ["plan", "--from-file", str(plan_path), "--backend", "mdanalysis"]
    )
    assert plan_result.exit_code == 0, plan_result.output
    plan_trace = _load_trace(plan_root)

    chat_root = tmp_path / "via_chat"
    monkeypatch.setenv("GMXA_RUN_ROOT", str(chat_root))
    chat_result = runner.invoke(
        app, ["chat", "--backend", "mdanalysis"], input="analyze RMSD\nexit\n"
    )
    assert chat_result.exit_code == 0, chat_result.output
    chat_trace = _load_trace(chat_root)

    run_steps = _comparable_steps(run_trace)
    plan_steps = _comparable_steps(plan_trace)
    chat_steps = _comparable_steps(chat_trace)
    assert run_steps == plan_steps == chat_steps
    assert run_steps[0]["skill"] == "rmsd"
    assert run_steps[0]["status"] == "ok"
    assert run_steps[0]["backend"] == "mdanalysis"
    assert "timeseries" in run_steps[0]["artifact_kinds"]
