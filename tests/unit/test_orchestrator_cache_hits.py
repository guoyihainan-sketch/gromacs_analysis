"""Resume cache hits must skip work and still update plan bookkeeping."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from tests.unit.orchestrator_helpers import EmptyParams, SleepParams

from gmx_agent.config.settings import Settings
from gmx_agent.core.artifact import Artifact, InputFile
from gmx_agent.core.dag import ExecutionPlan, PlanStep
from gmx_agent.core.orchestrator import PlanExecutionHooks, StepExecution, execute_execution_plan
from gmx_agent.core.skill import Skill, SkillResult, SkillStatus


def test_execute_execution_plan_step_cache_policy_skips_execution(
    tmp_path: Path,
    sleep_skill: type[Skill[Any]],
) -> None:
    """Resume-style cache: an injectable step policy can skip running a skill."""
    cached = StepExecution(
        skill="sleep_stub",
        result=SkillResult(
            skill="sleep_stub",
            status=SkillStatus.SKIPPED,
            metrics={},
            backend_used="mdanalysis",
            cache_hit=True,
        ),
        error=None,
        duration_s=0.0,
        fingerprint="cached-fp",
        input_files=(),
    )
    policy_calls: list[tuple[str, str]] = []

    def _policy(skill_name: str, fingerprint: str, input_files: tuple) -> StepExecution | None:
        policy_calls.append((skill_name, fingerprint))
        assert input_files is not None
        return cached if skill_name == "sleep_stub" else None

    plan = ExecutionPlan(
        targets=("sleep_stub",),
        layers=(("sleep_stub",),),
        steps=(PlanStep(skill="sleep_stub", requires=(), auto_added=False),),
    )
    outcomes = execute_execution_plan(
        plan,
        params_by_skill={"sleep_stub": SleepParams(seconds=5.0)},
        trace_id="cache-policy-trace",
        run_dir=tmp_path,
        backend_name="mdanalysis",
        settings=Settings(),
        strict_hash=False,
        max_workers=1,
        step_cache_policy=_policy,
    )

    assert len(outcomes) == 1
    assert outcomes[0] is cached
    assert policy_calls and policy_calls[0][0] == "sleep_stub"
    assert policy_calls[0][1]


def test_execute_execution_plan_hooks_fire_for_run_and_cached_steps(
    tmp_path: Path,
    sleep_skill: type[Skill[Any]],
) -> None:
    events: list[str] = []
    cached = StepExecution(
        skill="sleep_stub",
        result=SkillResult(
            skill="sleep_stub",
            status=SkillStatus.SKIPPED,
            metrics={},
            backend_used="mdanalysis",
            cache_hit=True,
        ),
        error=None,
        duration_s=0.0,
        fingerprint="cached-fp",
        input_files=(),
    )

    def _policy(skill_name: str, fingerprint: str, input_files: tuple) -> StepExecution | None:
        return cached

    hooks = PlanExecutionHooks(
        on_step_cached=lambda ex: events.append(f"cached:{ex.skill}"),
        on_step_done=lambda ex: events.append(f"done:{ex.skill}"),
    )
    plan = ExecutionPlan(
        targets=("sleep_stub",),
        layers=(("sleep_stub",),),
        steps=(PlanStep(skill="sleep_stub", requires=(), auto_added=False),),
    )
    execute_execution_plan(
        plan,
        params_by_skill={"sleep_stub": SleepParams(seconds=0.0)},
        trace_id="hooks-trace",
        run_dir=tmp_path,
        backend_name="mdanalysis",
        settings=Settings(),
        strict_hash=False,
        max_workers=1,
        step_cache_policy=_policy,
        hooks=hooks,
    )

    assert events == ["cached:sleep_stub", "done:sleep_stub"]


def test_cache_hit_absorbs_artifacts_and_cached_input_files(
    tmp_path: Path,
    dag_stub_skills: tuple[type[Skill[Any]], type[Skill[Any]]],
) -> None:
    """A cache hit must go through the same bookkeeping as a live step.

    Partition used to copy five lines of ``absorb`` and extend
    ``all_input_files`` from the freshly fingerprinted inputs, not from the
    cached ``StepExecution``. Downstream skills still need the cached
    artifacts, ``on_step_done`` must fire, and the manifest snapshot must
    record the cached input identity.
    """
    cached_input = InputFile(
        path=tmp_path / "cached-producer.dcd",
        size_bytes=42,
        mtime_ns=123,
    )
    cached_artifact = Artifact(
        kind="thing",
        path=Path("artifacts/producer_stub/thing.json"),
        producer="producer_stub",
        units=None,
        meta={},
        fingerprint="deadbeef",
    )
    cached = StepExecution(
        skill="producer_stub",
        result=SkillResult(
            skill="producer_stub",
            status=SkillStatus.SKIPPED,
            metrics={},
            backend_used="mdanalysis",
            cache_hit=True,
            artifacts=[cached_artifact],
        ),
        error=None,
        duration_s=0.0,
        fingerprint="cached-fp",
        input_files=(cached_input,),
    )
    events: list[str] = []
    collected: list[InputFile] = []

    def _policy(skill_name: str, fingerprint: str, input_files: tuple) -> StepExecution | None:
        return cached if skill_name == "producer_stub" else None

    plan = ExecutionPlan(
        targets=("consumer_stub",),
        layers=(("producer_stub",), ("consumer_stub",)),
        steps=(
            PlanStep(skill="producer_stub", requires=(), auto_added=False),
            PlanStep(skill="consumer_stub", requires=("producer_stub",), auto_added=True),
        ),
    )
    outcomes = execute_execution_plan(
        plan,
        params_by_skill={
            "producer_stub": EmptyParams(),
            "consumer_stub": EmptyParams(),
        },
        trace_id="cache-absorb-trace",
        run_dir=tmp_path,
        backend_name="mdanalysis",
        settings=Settings(),
        strict_hash=False,
        max_workers=1,
        step_cache_policy=_policy,
        hooks=PlanExecutionHooks(
            on_step_done=lambda ex: events.append(f"done:{ex.skill}"),
        ),
        all_input_files=collected,
    )

    by_skill = {outcome.skill: outcome for outcome in outcomes}
    assert events == ["done:producer_stub", "done:consumer_stub"]
    assert by_skill["producer_stub"] is cached
    consumer = by_skill["consumer_stub"]
    assert consumer.error is None
    assert consumer.result is not None
    assert consumer.result.status == SkillStatus.OK
    assert collected == [
        InputFile(
            path=tmp_path / "cached-producer.dcd",
            size_bytes=42,
            mtime_ns=123,
        )
    ]
