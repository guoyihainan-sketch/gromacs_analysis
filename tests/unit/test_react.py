"""ReAct experimental mode: autonomous step-by-step skill selection (ticket 25)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

import gmx_agent.skills  # noqa: F401 -- register built-in skills
import gmx_agent.skills.registry as registry_module
from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend
from gmx_agent.config.settings import Settings
from gmx_agent.core.artifact import ArtifactStore
from gmx_agent.core.errors import UserInputError
from gmx_agent.core.react import (
    DEFAULT_MAX_STEPS,
    REACT_TRACE_FILENAME,
    ReactResult,
    ReactStepRecord,
    run_react_loop,
    write_react_trace,
)
from gmx_agent.core.skill import Skill, SkillContext, SkillResult
from gmx_agent.llm.prompting import build_react_prompt, build_skill_catalog_text
from gmx_agent.skills.registry import all_skills, register


def _skill_ctx(tmp_path: Path) -> SkillContext:
    return SkillContext(
        backend=MDAnalysisBackend(),
        settings=Settings(),
        trace_id="test-trace",
        run_dir=tmp_path,
        artifacts=ArtifactStore(),
    )


def _run_react_loop(request: str, **kwargs: Any) -> ReactResult:
    return run_react_loop(
        request,
        skill_catalog=build_skill_catalog_text(),
        build_prompt=build_react_prompt,
        **kwargs,
    )


def _run_rmsd_action() -> str:
    return json.dumps(
        {
            "done": False,
            "skill": "rmsd",
            "params": {"demo": True},
            "rationale": "check backbone stability",
        }
    )


def _done_action(summary: str = "analysis complete") -> str:
    return json.dumps({"done": True, "summary": summary})


def test_react_loop_stops_when_model_declares_done(tmp_path: Path) -> None:
    calls: list[str] = []
    responses = [_run_rmsd_action(), _done_action("rmsd looks stable")]

    def generate(prompt: str) -> str:
        calls.append(prompt)
        return responses[len(calls) - 1]

    result = _run_react_loop(
        "check trajectory stability",
        generate=generate,
        skill_ctx=_skill_ctx(tmp_path),
    )

    assert len(calls) == 2
    assert result.stopped_reason == "declared_done"
    assert result.step_limit_hit is False
    assert result.warning is None
    assert len(result.steps) == 2
    assert result.steps[0].skill == "rmsd"
    assert result.steps[0].status == "ok"
    assert result.steps[1].action == "finish"
    assert result.steps[1].summary == "rmsd looks stable"


def test_react_loop_forced_stop_at_default_step_limit_returns_completed_results(
    tmp_path: Path,
) -> None:
    """A double that never declares completion must be cut off at step 15,
    with the results produced up to that point still returned."""
    calls: list[str] = []

    def never_done(prompt: str) -> str:
        calls.append(prompt)
        return _run_rmsd_action()

    result = _run_react_loop(
        "keep checking forever",
        generate=never_done,
        skill_ctx=_skill_ctx(tmp_path),
    )

    assert len(calls) == DEFAULT_MAX_STEPS == 15
    assert len(result.steps) == 15
    assert result.stopped_reason == "step_limit"
    assert result.step_limit_hit is True
    assert result.max_steps == 15
    assert result.warning is not None
    assert "15" in result.warning
    assert "not" in result.warning.lower()
    # Completed results are still present, not discarded.
    assert any(step.status == "ok" and step.skill == "rmsd" for step in result.steps)


def test_react_loop_step_limit_is_configurable(tmp_path: Path) -> None:
    calls: list[str] = []

    def never_done(prompt: str) -> str:
        calls.append(prompt)
        return _run_rmsd_action()

    result = _run_react_loop(
        "keep checking forever",
        generate=never_done,
        skill_ctx=_skill_ctx(tmp_path),
        max_steps=3,
    )

    assert len(calls) == 3
    assert len(result.steps) == 3
    assert result.stopped_reason == "step_limit"
    assert result.max_steps == 3


def test_react_loop_records_unparseable_output_and_continues(tmp_path: Path) -> None:
    responses = ["not json at all", _done_action()]
    calls: list[str] = []

    def generate(prompt: str) -> str:
        calls.append(prompt)
        return responses[len(calls) - 1]

    result = _run_react_loop(
        "analyze",
        generate=generate,
        skill_ctx=_skill_ctx(tmp_path),
    )

    assert len(calls) == 2
    assert result.steps[0].status == "rejected"
    assert result.steps[0].action == "parse_error"
    assert result.steps[1].action == "finish"


def test_react_loop_records_unknown_skill_and_continues(tmp_path: Path) -> None:
    bad_action = json.dumps(
        {"done": False, "skill": "not-a-real-skill", "params": {}, "rationale": "x"}
    )
    responses = [bad_action, _done_action()]
    calls: list[str] = []

    def generate(prompt: str) -> str:
        calls.append(prompt)
        return responses[len(calls) - 1]

    result = _run_react_loop(
        "analyze",
        generate=generate,
        skill_ctx=_skill_ctx(tmp_path),
    )

    assert result.steps[0].status == "rejected"
    assert result.steps[0].action == "invalid_action"
    assert "not-a-real-skill" in (result.steps[0].error or "")


def test_react_loop_records_invalid_params_and_continues(tmp_path: Path) -> None:
    bad_params_action = json.dumps(
        {
            "done": False,
            "skill": "rmsd",
            "params": {"demo": "not-a-bool-but-a-weird-string-value"},
            "rationale": "x",
        }
    )
    responses = [bad_params_action, _done_action()]
    calls: list[str] = []

    def generate(prompt: str) -> str:
        calls.append(prompt)
        return responses[len(calls) - 1]

    result = _run_react_loop(
        "analyze",
        generate=generate,
        skill_ctx=_skill_ctx(tmp_path),
    )

    assert result.steps[0].status == "rejected"
    assert result.steps[0].skill == "rmsd"


class _BoomParams(BaseModel):
    pass


@pytest.fixture
def _restore_skill_registry() -> Iterator[None]:
    before = dict(registry_module._REGISTRY)
    try:
        yield
    finally:
        registry_module._REGISTRY.clear()
        registry_module._REGISTRY.update(before)


def test_react_loop_records_skill_runtime_failure_and_continues(
    tmp_path: Path, _restore_skill_registry: None
) -> None:
    class AlwaysFail(Skill[_BoomParams]):
        name = "always_fail"
        description = "raises so ReAct can record a failed skill run"
        produces = ()
        Params = _BoomParams
        supports_frame_parallel = False
        calls_backend = False

        def run(self, ctx: SkillContext, params: _BoomParams) -> SkillResult:
            raise UserInputError("skill exploded")

    register(AlwaysFail)

    fail_action = json.dumps(
        {
            "done": False,
            "skill": "always_fail",
            "params": {},
            "rationale": "exercise the failure path",
        }
    )
    responses = [fail_action, _done_action()]
    calls: list[str] = []

    def generate(prompt: str) -> str:
        calls.append(prompt)
        return responses[len(calls) - 1]

    result = _run_react_loop(
        "analyze",
        generate=generate,
        skill_ctx=_skill_ctx(tmp_path),
    )

    assert len(calls) == 2
    assert result.stopped_reason == "declared_done"
    assert result.steps[0].status == "failed"
    assert result.steps[0].action == "run_skill"
    assert result.steps[0].skill == "always_fail"
    assert result.steps[0].error == "skill exploded"
    assert result.steps[1].action == "finish"


def test_react_loop_feeds_history_into_next_prompt(tmp_path: Path) -> None:
    responses = [_run_rmsd_action(), _done_action()]
    prompts: list[str] = []

    def generate(prompt: str) -> str:
        prompts.append(prompt)
        return responses[len(prompts) - 1]

    _run_react_loop("analyze", generate=generate, skill_ctx=_skill_ctx(tmp_path))

    assert "rmsd" in prompts[1]
    assert "step 2" in prompts[1].lower()


def test_build_react_prompt_mentions_step_budget() -> None:
    catalog = build_skill_catalog_text()
    prompt = build_react_prompt(
        "analyze",
        skill_catalog=catalog,
        history=[],
        step_number=1,
        max_steps=15,
    )

    assert "This is step 1 of at most 15" in prompt
    assert "User request: analyze" in prompt
    assert "Registered skills and their parameters:" in prompt
    names = list(all_skills())
    assert names
    for name in names:
        assert name in prompt


def test_build_react_prompt_keeps_catalog_at_step_limit_with_full_history() -> None:
    catalog = build_skill_catalog_text()
    history = [
        ReactStepRecord(
            step=index,
            raw_output="",
            action="parse_error",
            skill=None,
            params=None,
            rationale=None,
            status="rejected",
            error="not json",
        )
        for index in range(1, 15)
    ]
    prompt = build_react_prompt(
        "analyze",
        skill_catalog=catalog,
        history=history,
        step_number=15,
        max_steps=15,
    )

    assert "This is step 15 of at most 15" in prompt
    assert "Registered skills and their parameters:" in prompt
    names = list(all_skills())
    assert names
    for name in names:
        assert name in prompt


def test_react_result_to_json_round_trips_shape() -> None:
    result = _run_react_loop(
        "analyze",
        generate=lambda _prompt: _done_action("done"),
        skill_ctx=_skill_ctx(Path.cwd()),
    )
    payload = result.to_json()

    assert payload["mode"] == "react"
    assert payload["stopped_reason"] == "declared_done"
    assert payload["step_limit_hit"] is False
    assert len(payload["steps"]) == 1


def test_react_loop_does_not_stop_when_done_is_string_false(tmp_path: Path) -> None:
    """Regression: {"done": "false"} must not terminate — only JSON true does."""
    string_false = json.dumps({"done": "false", "summary": "premature"})
    responses = [string_false, _done_action()]
    calls: list[str] = []

    def generate(prompt: str) -> str:
        calls.append(prompt)
        return responses[len(calls) - 1]

    result = _run_react_loop(
        "analyze",
        generate=generate,
        skill_ctx=_skill_ctx(tmp_path),
    )

    assert len(calls) == 2
    assert result.stopped_reason == "declared_done"
    assert result.steps[0].status == "rejected"
    assert result.steps[0].action == "invalid_action"
    assert result.steps[1].action == "finish"


def test_react_loop_stops_on_time_limit_with_warning(tmp_path: Path) -> None:
    clock = {"t": 0.0}

    def monotonic() -> float:
        return clock["t"]

    def never_done(_prompt: str) -> str:
        clock["t"] += 1.0
        return _run_rmsd_action()

    result = _run_react_loop(
        "keep checking forever",
        generate=never_done,
        skill_ctx=_skill_ctx(tmp_path),
        max_steps=100,
        max_duration_s=5.0,
        monotonic=monotonic,
    )

    assert result.stopped_reason == "time_limit"
    assert result.warning is not None
    assert "time" in result.warning.lower() or "duration" in result.warning.lower()
    assert len(result.steps) == 5


def test_write_react_trace_persists_to_disk(tmp_path: Path) -> None:
    result = _run_react_loop(
        "analyze",
        generate=lambda _prompt: _done_action("done"),
        skill_ctx=_skill_ctx(tmp_path),
    )

    path = write_react_trace(tmp_path, result)

    assert path.is_file()
    payload = json.loads(path.read_text())
    assert payload["stopped_reason"] == "declared_done"


def test_write_react_trace_does_not_leave_partial_file_on_mid_write_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = ReactResult(
        request="analyze",
        steps=[],
        max_steps=DEFAULT_MAX_STEPS,
        stopped_reason="declared_done",
        warning=None,
    )
    original = Path.write_text

    def write_half_then_fail(
        self: Path,
        data: str,
        encoding: str | None = None,
        errors: str | None = None,
        newline: str | None = None,
    ) -> int:
        original(
            self, data[: max(1, len(data) // 2)], encoding=encoding, errors=errors, newline=newline
        )
        raise OSError("simulated mid-write failure")

    monkeypatch.setattr(Path, "write_text", write_half_then_fail)

    with pytest.raises(OSError, match="simulated mid-write failure"):
        write_react_trace(tmp_path, result)

    assert not (tmp_path / REACT_TRACE_FILENAME).exists()
