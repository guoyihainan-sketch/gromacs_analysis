from __future__ import annotations

from typing import ClassVar

from pydantic import BaseModel, Field

from gmx_agent.core.capability import Capability
from gmx_agent.core.skill import Skill, SkillContext, SkillResult, SkillStatus


class FakeThirdPartyParams(BaseModel):
    example: str = Field(
        default="value",
        description="A placeholder parameter, just to exercise the Params seam.",
    )


class FakeThirdPartySkill(Skill[FakeThirdPartyParams]):
    name = "fake-third-party"
    description = "A fake skill simulating third-party entry-point registration."
    requires: ClassVar[tuple[str, ...]] = ()
    produces: ClassVar[tuple[str, ...]] = ("timeseries",)
    Params = FakeThirdPartyParams
    required_capabilities: ClassVar[frozenset[Capability]] = frozenset()
    supports_frame_parallel: ClassVar[bool] = False

    def run(self, ctx: SkillContext, params: FakeThirdPartyParams) -> SkillResult:
        return SkillResult(skill=self.name, status=SkillStatus.OK, metrics={})
