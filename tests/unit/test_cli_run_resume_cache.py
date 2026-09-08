"""`--resume`'s reusability seam: `_can_reuse_step` decides whether a previous
step's recorded result may stand in for re-running it. `INTERRUPTED` must
never qualify, independent of fingerprint match -- an interrupted step's
artifacts (if any exist at all) are not trustworthy evidence of completion.
"""

from __future__ import annotations

from gmx_agent.core.run_directory import TraceStep
from gmx_agent.core.run_serialization import _can_reuse_step
from gmx_agent.core.skill import SkillStatus


def _step(status: str, fingerprint: str = "fp") -> TraceStep:
    return TraceStep(
        skill="rmsd",
        status=status,
        backend="mdanalysis",
        duration_s=0.1,
        cache_hit=False,
        warnings=[],
        artifacts=[],
        fingerprint=fingerprint,
    )


def test_interrupted_step_is_never_reusable_even_with_matching_fingerprint() -> None:
    previous = _step(SkillStatus.INTERRUPTED.value, fingerprint="fp")

    assert _can_reuse_step(previous, "fp") is False


def test_ok_step_with_matching_fingerprint_is_reusable() -> None:
    previous = _step(SkillStatus.OK.value, fingerprint="fp")

    assert _can_reuse_step(previous, "fp") is True


def test_failed_step_is_never_reusable() -> None:
    previous = _step(SkillStatus.FAILED.value, fingerprint="fp")

    assert _can_reuse_step(previous, "fp") is False
