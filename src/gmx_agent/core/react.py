"""ReAct experimental mode.

Autonomous step-by-step orchestration: at every step the model sees the
skill catalog and the history of prior steps (choice + outcome) and must
emit exactly one JSON action -- run a skill with some params, or declare the
task done. This is the "no upfront plan" counterpart to one-shot
NL-planning: that path asks the model for one complete plan and then executes it
deterministically (with bounded self-correction on the *generation* step
only); this module asks the model to choose again after every result, one
skill call at a time, with no plan ever produced up front.

Off by default (`--react` in `cli/plan.py`) and hard-capped at `max_steps`
(default `DEFAULT_MAX_STEPS`) because a local, 7B-class model calling tools
autonomously across many turns fails in ways bounded NL-plan
self-correction does not: it forgets to ever emit `"done": true`, invents
skill or parameter names, or breaks structured output entirely partway
through a session. The hard step cap is the only thing standing between an
autonomous tool-calling loop and an unbounded one -- see the README's
"Experimental: ReAct mode" section for why this stays off by default.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from gmx_agent.core.errors import UserInputError
from gmx_agent.core.orchestrator import StepExecution, run_skill_in_process
from gmx_agent.core.plan import extract_json_from_model_text
from gmx_agent.core.skill import SkillContext
from gmx_agent.llm.prompting import REACT_JSON_BOOLEAN_HINT, build_skill_catalog_text
from gmx_agent.skills.registry import get_skill

DEFAULT_MAX_STEPS = 15

Monotonic = Callable[[], float]

# A sibling of `manifest.json`/`plan.json`/`trace.json` (see
# `core/run_directory.py`), not a fifth field bolted onto one of those.
# `trace.json`'s `steps` are one entry per DAG-scheduled *skill*;
# a ReAct step is one entry per *model turn*, several of
# which may never reach a skill at all (parse errors, unknown skill names,
# invalid params). Forcing both shapes into one schema would make every
# reader of `trace.json` (report renderers included)
# branch on a `mode` field just to know which of two incompatible shapes
# a given step record holds.
REACT_TRACE_FILENAME = "react_trace.json"

GenerateText = Callable[[str], str]


@dataclass(frozen=True)
class ReactStepRecord:
    """One loop iteration: what the model chose, and what happened.

    This *is* the "circle each step's choice and result into the execution
    trace metadata" checklist item -- every field here is written verbatim
    to `react_trace.json` by `write_react_trace()`, not summarized or
    dropped.
    """

    step: int
    raw_output: str
    action: str  # "run_skill" | "finish" | "parse_error" | "invalid_action"
    skill: str | None
    params: dict[str, Any] | None
    rationale: str | None
    status: str  # "ok" | "failed" | "declared_done" | "rejected"
    summary: str | None = None
    error: str | None = None

    def to_json(self) -> dict[str, Any]:
        return {
            "step": self.step,
            "raw_output": self.raw_output,
            "action": self.action,
            "skill": self.skill,
            "params": self.params,
            "rationale": self.rationale,
            "status": self.status,
            "summary": self.summary,
            "error": self.error,
        }


@dataclass(frozen=True)
class ReactResult:
    request: str
    steps: list[ReactStepRecord]
    max_steps: int
    stopped_reason: str  # "declared_done" | "step_limit" | "time_limit"
    warning: str | None

    @property
    def step_limit_hit(self) -> bool:
        return self.stopped_reason == "step_limit"

    @property
    def time_limit_hit(self) -> bool:
        return self.stopped_reason == "time_limit"

    def to_json(self) -> dict[str, Any]:
        return {
            "mode": "react",
            "request": self.request,
            "max_steps": self.max_steps,
            "step_count": len(self.steps),
            "stopped_reason": self.stopped_reason,
            "step_limit_hit": self.step_limit_hit,
            "time_limit_hit": self.time_limit_hit,
            "warning": self.warning,
            "steps": [step.to_json() for step in self.steps],
        }


def step_limit_warning(max_steps: int) -> str:
    """Message shown when the step cap, not the model, ended the loop.

    Deliberately explicit that this is a forced stop rather than a genuine
    completion, per the checklist's "clear warning" requirement.
    """
    return (
        f"react mode was forcibly stopped after reaching the step limit "
        f"({max_steps} steps) without the model ever declaring the task "
        "complete. This is NOT a genuine completion -- it is a budget "
        "cutoff. Returning whatever results were produced before the cutoff."
    )


def time_limit_warning(max_duration_s: float) -> str:
    """Message shown when the wall-clock cap, not the model, ended the loop."""
    return (
        f"react mode was forcibly stopped after reaching the time limit "
        f"({max_duration_s:g}s) without the model ever declaring the task "
        "complete. This is NOT a genuine completion -- it is a budget "
        "cutoff. Returning whatever results were produced before the cutoff."
    )


def _history_line(record: ReactStepRecord) -> str:
    if record.action == "finish":
        return f"declared done ({record.summary or 'no summary given'})"
    if record.action in ("parse_error", "invalid_action"):
        return f"action was rejected: {record.error}"
    if record.status == "ok":
        return f"ran skill '{record.skill}' with params {record.params} -> ok: {record.summary}"
    return f"ran skill '{record.skill}' with params {record.params} -> failed: {record.error}"


def build_react_prompt(
    request: str,
    *,
    skill_catalog: str,
    history: list[ReactStepRecord],
    step_number: int,
    max_steps: int,
) -> str:
    """Compose the prompt for one ReAct loop iteration."""
    from gmx_agent.llm.prompting import _join_dropping_oversized_optional

    required = [
        "You are a molecular dynamics analysis agent operating autonomously.",
        "At every turn you choose exactly ONE action: run one analysis skill, "
        "or declare that the user's request is fully satisfied.",
        "Return ONLY valid JSON (no prose) matching ONE of these two shapes:",
        "{",
        '  "done": false,',
        '  "skill": "<registered skill name>",',
        '  "params": { ... skill-specific params, including trajectory/topology ... },',
        '  "rationale": "why this action, right now"',
        "}",
        "or",
        "{",
        '  "done": true,',
        '  "summary": "what was accomplished and why the request is satisfied"',
        "}",
        "",
        REACT_JSON_BOOLEAN_HINT,
        "",
        f"This is step {step_number} of at most {max_steps}. If you have not "
        "yet gathered enough information to satisfy the request, do not "
        'declare "done": true.',
        "",
        f"User request: {request}",
    ]
    optional: list[list[str]] = []
    if skill_catalog:
        optional.append(["", "Registered skills and their parameters:", skill_catalog])
    if history:
        optional.append(
            [
                "",
                "Steps taken so far:",
                *[f"- step {record.step}: {_history_line(record)}" for record in history],
            ]
        )
    return _join_dropping_oversized_optional(required, optional)


def _parse_action(raw_text: str) -> dict[str, Any]:
    parsed = extract_json_from_model_text(raw_text)
    if not isinstance(parsed, dict):
        raise UserInputError("model output must be a JSON object")
    return parsed


def _skill_result_summary(execution: StepExecution) -> str:
    if execution.result is None:
        return ""
    return ", ".join(
        f"{name}={metric.render()}" for name, metric in execution.result.metrics.items()
    )


def _record_rejected(
    *,
    step_number: int,
    raw_text: str,
    action: str,
    skill: str | None,
    params: dict[str, Any] | None,
    rationale: str | None,
    error: str,
) -> ReactStepRecord:
    return ReactStepRecord(
        step=step_number,
        raw_output=raw_text,
        action=action,
        skill=skill,
        params=params,
        rationale=rationale,
        status="rejected",
        error=error,
    )


def run_react_loop(
    request: str,
    *,
    generate: GenerateText,
    skill_ctx: SkillContext,
    max_steps: int = DEFAULT_MAX_STEPS,
    max_duration_s: float | None = None,
    skill_catalog: str | None = None,
    monotonic: Monotonic = time.monotonic,
) -> ReactResult:
    """Run the autonomous choose-one-skill-per-turn loop.

    `skill_ctx` (and its `ArtifactStore`) is shared and mutated across every
    step's skill invocation. Unlike the deterministic DAG, steps
    here are never run in parallel: each choice depends on the model having
    seen the previous step's outcome, so there is nothing to parallelize.

    A rejected turn (unparseable output, unknown skill, invalid params, or a
    skill that raised) does not stop the loop -- it is recorded and fed back
    into the next prompt so the model can try to recover within its
    remaining step budget, mirroring how a human would react to a failed
    tool call. There is no separate self-correction subroutine (NL planning's
    applies only to that path's single plan-generation call); the
    ReAct loop's own iteration *is* the correction mechanism here.
    """
    catalog = skill_catalog if skill_catalog is not None else build_skill_catalog_text()
    history: list[ReactStepRecord] = []
    duration_budget = (
        max_duration_s if max_duration_s is not None else skill_ctx.settings.react_max_duration_s
    )
    started_at = monotonic()

    for step_number in range(1, max_steps + 1):
        if monotonic() - started_at >= duration_budget:
            return ReactResult(
                request=request,
                steps=history,
                max_steps=max_steps,
                stopped_reason="time_limit",
                warning=time_limit_warning(duration_budget),
            )

        prompt = build_react_prompt(
            request,
            skill_catalog=catalog,
            history=history,
            step_number=step_number,
            max_steps=max_steps,
        )
        raw_text = generate(prompt)

        try:
            action = _parse_action(raw_text)
        except UserInputError as exc:
            history.append(
                _record_rejected(
                    step_number=step_number,
                    raw_text=raw_text,
                    action="parse_error",
                    skill=None,
                    params=None,
                    rationale=None,
                    error=str(exc),
                )
            )
            continue

        if action.get("done") is True:
            summary = str(action.get("summary") or "")
            history.append(
                ReactStepRecord(
                    step=step_number,
                    raw_output=raw_text,
                    action="finish",
                    skill=None,
                    params=None,
                    rationale=None,
                    status="declared_done",
                    summary=summary,
                )
            )
            return ReactResult(
                request=request,
                steps=history,
                max_steps=max_steps,
                stopped_reason="declared_done",
                warning=None,
            )

        raw_skill = action.get("skill")
        raw_params = action.get("params")
        params_raw: dict[str, Any] = raw_params if isinstance(raw_params, dict) else {}
        raw_rationale = action.get("rationale")
        rationale = str(raw_rationale) if raw_rationale is not None else None

        if not isinstance(raw_skill, str) or not raw_skill:
            history.append(
                _record_rejected(
                    step_number=step_number,
                    raw_text=raw_text,
                    action="invalid_action",
                    skill=None,
                    params=params_raw,
                    rationale=rationale,
                    error="action must set 'done': true or a non-empty 'skill' name",
                )
            )
            continue
        skill_name = raw_skill

        try:
            skill_cls = get_skill(skill_name)
        except UserInputError as exc:
            history.append(
                _record_rejected(
                    step_number=step_number,
                    raw_text=raw_text,
                    action="invalid_action",
                    skill=skill_name,
                    params=params_raw,
                    rationale=rationale,
                    error=str(exc),
                )
            )
            continue

        try:
            params = skill_cls.Params(**params_raw)
        except ValidationError as exc:
            history.append(
                _record_rejected(
                    step_number=step_number,
                    raw_text=raw_text,
                    action="invalid_action",
                    skill=skill_name,
                    params=params_raw,
                    rationale=rationale,
                    error=str(exc),
                )
            )
            continue

        execution = run_skill_in_process(
            skill_cls,
            params,
            skill_ctx=skill_ctx,
            strict_hash=skill_ctx.strict_hash,
            frame_parallel=skill_ctx.frame_parallel,
        )

        if execution.error is not None:
            history.append(
                ReactStepRecord(
                    step=step_number,
                    raw_output=raw_text,
                    action="run_skill",
                    skill=skill_name,
                    params=params_raw,
                    rationale=rationale,
                    status="failed",
                    error=execution.error.message,
                )
            )
            continue

        history.append(
            ReactStepRecord(
                step=step_number,
                raw_output=raw_text,
                action="run_skill",
                skill=skill_name,
                params=params_raw,
                rationale=rationale,
                status="ok",
                summary=_skill_result_summary(execution),
            )
        )

    return ReactResult(
        request=request,
        steps=history,
        max_steps=max_steps,
        stopped_reason="step_limit",
        warning=step_limit_warning(max_steps),
    )


def write_react_trace(run_dir: Path, result: ReactResult) -> Path:
    """Persist the per-step choice/outcome trace to its own file.

    See the `REACT_TRACE_FILENAME` docstring for why this is a sibling file
    rather than a new field folded into `trace.json`.
    """
    path = run_dir / REACT_TRACE_FILENAME
    path.write_text(json.dumps(result.to_json(), indent=2), encoding="utf-8")
    return path


__all__ = [
    "DEFAULT_MAX_STEPS",
    "REACT_TRACE_FILENAME",
    "ReactResult",
    "ReactStepRecord",
    "build_react_prompt",
    "run_react_loop",
    "step_limit_warning",
    "time_limit_warning",
    "write_react_trace",
]
