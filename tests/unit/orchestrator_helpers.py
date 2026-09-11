"""Shared stubs and registry archive for orchestrator seam tests."""

from __future__ import annotations

import multiprocessing
from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from gmx_agent.core.artifact import Artifact
from gmx_agent.core.skill import (
    Metric,
    PbcCheckInputs,
    Skill,
    SkillContext,
    SkillResult,
    SkillStatus,
)


class SleepParams(BaseModel):
    seconds: float = 0.05


class EmptyParams(BaseModel):
    pass


class RanFlagParams(BaseModel):
    ran_flag: Path


class OrderParams(BaseModel):
    role: str
    sentinel: Path
    done_dir: Path


class SuicideParams(BaseModel):
    pass


class HoldParams(BaseModel):
    role: str
    slow_started: Path
    hold: Path


class PbcStubParams(BaseModel):
    topology: Path
    trajectory: Path


def process_pool(workers: int = 2, *, start_method: str = "fork") -> ProcessPoolExecutor:
    return ProcessPoolExecutor(
        max_workers=workers, mp_context=multiprocessing.get_context(start_method)
    )


@contextmanager
def archived_skill_registry(**skills: type[Skill[Any]]) -> Iterator[None]:
    """Install stub skills, then restore the process-wide registry."""
    from gmx_agent.skills import registry

    original = dict(registry._REGISTRY)
    registry._REGISTRY.update(skills)
    try:
        yield
    finally:
        registry._REGISTRY.clear()
        registry._REGISTRY.update(original)


def make_sleep_skill() -> type[Skill[Any]]:
    class SleepSkill(Skill[SleepParams]):
        name = "sleep_stub"
        description = "sleep stub"
        produces = ()
        Params = SleepParams

        def run(self, ctx: SkillContext, params: SleepParams) -> SkillResult:
            import time

            time.sleep(params.seconds)
            return SkillResult(
                skill=self.name,
                status=SkillStatus.OK,
                metrics={},
                backend_used=ctx.backend.name,
            )

    return SleepSkill


def make_producer_consumer_skills() -> tuple[type[Skill[Any]], type[Skill[Any]]]:
    class ProducerStub(Skill[EmptyParams]):
        name = "producer_stub"
        description = "producer stub"
        produces = ("thing",)
        Params = EmptyParams

        def run(self, ctx: SkillContext, params: EmptyParams) -> SkillResult:
            artifact = Artifact(
                kind="thing",
                path=Path("artifacts/producer_stub/thing.json"),
                producer=self.name,
                units=None,
                meta={},
                fingerprint="deadbeef",
            )
            ctx.artifacts.add(artifact)
            return SkillResult(
                skill=self.name,
                status=SkillStatus.OK,
                metrics={},
                backend_used=ctx.backend.name,
                artifacts=[artifact],
            )

    class ConsumerStub(Skill[EmptyParams]):
        name = "consumer_stub"
        description = "consumer stub"
        produces = ()
        requires = ("producer_stub",)
        Params = EmptyParams

        def run(self, ctx: SkillContext, params: EmptyParams) -> SkillResult:
            ctx.artifacts.get("thing", producer="producer_stub")
            return SkillResult(
                skill=self.name,
                status=SkillStatus.OK,
                metrics={},
                backend_used=ctx.backend.name,
            )

    return ProducerStub, ConsumerStub


def make_order_skill() -> type[Skill[Any]]:
    class OrderSkill(Skill[OrderParams]):
        name = "order_stub"
        description = "sentinel-ordered stub"
        produces = ()
        Params = OrderParams

        def run(self, ctx: SkillContext, params: OrderParams) -> SkillResult:
            import time

            if params.role == "slow":
                deadline = time.monotonic() + 5.0
                while not params.sentinel.is_file():
                    if time.monotonic() > deadline:
                        raise AssertionError("slow step never saw fast sentinel; pool was serial")
                    time.sleep(0.01)
                (params.done_dir / "slow").write_text("1")
            else:
                (params.done_dir / "fast").write_text("1")
                params.sentinel.write_text("go")
            return SkillResult(
                skill=self.name,
                status=SkillStatus.OK,
                metrics={},
                backend_used=ctx.backend.name,
            )

    return OrderSkill


def make_suicide_skill() -> type[Skill[Any]]:
    class SuicideSkill(Skill[SuicideParams]):
        name = "suicide_stub"
        description = "suicide stub"
        produces = ()
        Params = SuicideParams

        def run(self, ctx: SkillContext, params: SuicideParams) -> SkillResult:
            import os

            os._exit(1)
            raise AssertionError("unreachable")  # pragma: no cover

    return SuicideSkill


def make_slow_producer_consumer_skills() -> tuple[type[Skill[Any]], type[Skill[Any]]]:
    class SlowProducerStub(Skill[SleepParams]):
        name = "slow_producer_stub"
        description = "slow producer stub"
        produces = ("thing",)
        Params = SleepParams

        def run(self, ctx: SkillContext, params: SleepParams) -> SkillResult:
            import time

            time.sleep(params.seconds)
            artifact = Artifact(
                kind="thing",
                path=Path("artifacts/slow_producer_stub/thing.json"),
                producer=self.name,
                units=None,
                meta={},
                fingerprint="deadbeef",
            )
            ctx.artifacts.add(artifact)
            return SkillResult(
                skill=self.name,
                status=SkillStatus.OK,
                metrics={},
                backend_used=ctx.backend.name,
                artifacts=[artifact],
            )

    class ConsumerStub(Skill[EmptyParams]):
        name = "consumer_stub"
        description = "consumer stub"
        produces = ()
        requires = ("slow_producer_stub",)
        Params = EmptyParams

        def run(self, ctx: SkillContext, params: EmptyParams) -> SkillResult:
            ctx.artifacts.get("thing", producer="slow_producer_stub")
            return SkillResult(
                skill=self.name,
                status=SkillStatus.OK,
                metrics={},
                backend_used=ctx.backend.name,
            )

    return SlowProducerStub, ConsumerStub


def make_hold_skill() -> type[Skill[Any]]:
    class HoldSkill(Skill[HoldParams]):
        name = "hold_stub"
        description = "fast completes after slow starts; slow waits on a hold file"
        produces = ()
        Params = HoldParams

        def run(self, ctx: SkillContext, params: HoldParams) -> SkillResult:
            import time

            if params.role == "slow":
                params.slow_started.write_text("1")
                deadline = time.monotonic() + 10.0
                while params.hold.is_file():
                    if time.monotonic() > deadline:
                        raise AssertionError("slow step was never released")
                    time.sleep(0.01)
            else:
                deadline = time.monotonic() + 5.0
                while not params.slow_started.is_file():
                    if time.monotonic() > deadline:
                        raise AssertionError("slow sibling never started; pool was serial")
                    time.sleep(0.01)
            return SkillResult(
                skill=self.name,
                status=SkillStatus.OK,
                metrics={},
                backend_used=ctx.backend.name,
            )

    return HoldSkill


def make_interrupt_and_ok_skills() -> tuple[type[Skill[Any]], type[Skill[Any]]]:
    class InterruptSkill(Skill[EmptyParams]):
        name = "interrupt_stub"
        description = "raises KeyboardInterrupt"
        produces = ()
        Params = EmptyParams

        def run(self, ctx: SkillContext, params: EmptyParams) -> SkillResult:
            raise KeyboardInterrupt

    class OkSkill(Skill[EmptyParams]):
        name = "ok_stub"
        description = "completes"
        produces = ()
        Params = EmptyParams

        def run(self, ctx: SkillContext, params: EmptyParams) -> SkillResult:
            return SkillResult(
                skill=self.name,
                status=SkillStatus.OK,
                metrics={},
                backend_used=ctx.backend.name,
            )

    return InterruptSkill, OkSkill


def make_three_layer_timeout_chain_skills() -> tuple[
    type[Skill[Any]], type[Skill[Any]], type[Skill[Any]], type[Skill[Any]]
]:
    class TimeoutStub(Skill[SleepParams]):
        name = "timeout_stub"
        description = "sleeps past the step timeout"
        produces = ()
        Params = SleepParams

        def run(self, ctx: SkillContext, params: SleepParams) -> SkillResult:
            import time

            time.sleep(params.seconds)
            return SkillResult(
                skill=self.name,
                status=SkillStatus.OK,
                metrics={},
                backend_used=ctx.backend.name,
            )

    class ProducerStub(Skill[EmptyParams]):
        name = "producer_stub"
        description = "fast producer"
        produces = ("thing",)
        Params = EmptyParams

        def run(self, ctx: SkillContext, params: EmptyParams) -> SkillResult:
            artifact = Artifact(
                kind="thing",
                path=Path("artifacts/producer_stub/thing.json"),
                producer=self.name,
                units=None,
                meta={},
                fingerprint="deadbeef",
            )
            ctx.artifacts.add(artifact)
            return SkillResult(
                skill=self.name,
                status=SkillStatus.OK,
                metrics={},
                backend_used=ctx.backend.name,
                artifacts=[artifact],
            )

    class MidStub(Skill[EmptyParams]):
        name = "mid_stub"
        description = "layer 1 consumer"
        produces = ("mid",)
        requires = ("producer_stub",)
        Params = EmptyParams

        def run(self, ctx: SkillContext, params: EmptyParams) -> SkillResult:
            ctx.artifacts.get("thing", producer="producer_stub")
            artifact = Artifact(
                kind="mid",
                path=Path("artifacts/mid_stub/mid.json"),
                producer=self.name,
                units=None,
                meta={},
                fingerprint="cafebabe",
            )
            ctx.artifacts.add(artifact)
            return SkillResult(
                skill=self.name,
                status=SkillStatus.OK,
                metrics={},
                backend_used=ctx.backend.name,
                artifacts=[artifact],
            )

    class FinalStub(Skill[EmptyParams]):
        name = "final_stub"
        description = "layer 2 consumer"
        produces = ()
        requires = ("mid_stub",)
        Params = EmptyParams

        def run(self, ctx: SkillContext, params: EmptyParams) -> SkillResult:
            ctx.artifacts.get("mid", producer="mid_stub")
            return SkillResult(
                skill=self.name,
                status=SkillStatus.OK,
                metrics={"completed": Metric(1.0)},
                backend_used=ctx.backend.name,
            )

    return TimeoutStub, ProducerStub, MidStub, FinalStub


def make_three_level_fail_chain_skills() -> tuple[
    type[Skill[Any]], type[Skill[Any]], type[Skill[Any]]
]:
    class FailAncestorStub(Skill[EmptyParams]):
        name = "fail_ancestor_stub"
        description = "fails so dependents must block"
        produces = ("thing",)
        Params = EmptyParams

        def run(self, ctx: SkillContext, params: EmptyParams) -> SkillResult:
            raise ValueError("ancestor failed on purpose")

    class MidStub(Skill[EmptyParams]):
        name = "mid_stub"
        description = "depends on fail_ancestor_stub"
        produces = ("mid",)
        requires = ("fail_ancestor_stub",)
        Params = EmptyParams

        def run(self, ctx: SkillContext, params: EmptyParams) -> SkillResult:
            ctx.artifacts.get("thing", producer="fail_ancestor_stub")
            artifact = Artifact(
                kind="mid",
                path=Path("artifacts/mid_stub/mid.json"),
                producer=self.name,
                units=None,
                meta={},
                fingerprint="cafebabe",
            )
            ctx.artifacts.add(artifact)
            return SkillResult(
                skill=self.name,
                status=SkillStatus.OK,
                metrics={},
                backend_used=ctx.backend.name,
            )

    class GrandchildStub(Skill[RanFlagParams]):
        name = "grandchild_stub"
        description = "depends on mid_stub"
        produces = ()
        requires = ("mid_stub",)
        Params = RanFlagParams

        def run(self, ctx: SkillContext, params: RanFlagParams) -> SkillResult:
            params.ran_flag.write_text("ran")
            ctx.artifacts.get("mid", producer="mid_stub")
            return SkillResult(
                skill=self.name,
                status=SkillStatus.OK,
                metrics={},
                backend_used=ctx.backend.name,
            )

    return FailAncestorStub, MidStub, GrandchildStub


def make_pbc_stub_skill() -> type[Skill[Any]]:
    class PbcStub(Skill[PbcStubParams]):
        name = "pbc_stub"
        description = "declares PBC inputs so check_pbc is reached"
        produces = ()
        Params = PbcStubParams

        def pbc_check_inputs(self, params: PbcStubParams) -> PbcCheckInputs:
            return PbcCheckInputs(
                topology=params.topology,
                trajectory=params.trajectory,
                selection="protein",
            )

        def run(self, ctx: SkillContext, params: PbcStubParams) -> SkillResult:
            (ctx.run_dir / "pbc-stub-ran").write_text("ran")
            return SkillResult(
                skill=self.name,
                status=SkillStatus.OK,
                metrics={},
                backend_used=ctx.backend.name,
            )

    return PbcStub


def make_log_stub_skill() -> type[Skill[Any]]:
    class LogStub(Skill[EmptyParams]):
        name = "log_stub"
        description = "logs from the worker so the pool log file can be checked"
        produces = ()
        Params = EmptyParams

        def run(self, ctx: SkillContext, params: EmptyParams) -> SkillResult:
            import logging

            logging.getLogger("gmx_agent.worker").info("worker-pool-log-marker-c6")
            return SkillResult(
                skill=self.name,
                status=SkillStatus.OK,
                metrics={},
                backend_used=ctx.backend.name,
            )

    return LogStub
