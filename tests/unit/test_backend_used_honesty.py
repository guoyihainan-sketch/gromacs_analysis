"""Guard test: `SkillResult.backend_used` honesty (ticket 32 item 2).

`backend_used` always reports `ctx.backend.name` -- the backend the run was
*configured* with -- regardless of whether a skill's `run()` actually calls
any `Backend.compute_*` method. `pca` does not (ticket 14: it calls
MDAnalysis's `PCA` class directly, with no `Backend.compute_pca` seam), so
without a separate signal, a reader has no way to tell "this ran through a
capability-negotiated backend" from "this backend name was just the run's
configured default and this skill never asked it to compute anything".

`Skill.calls_backend` is that signal, declared the same way ticket 16's
`supports_frame_parallel` is: default `True`, explicit `False` override on
the one skill for which it's actually false.
"""

from __future__ import annotations

from gmx_agent.skills.registry import all_skills, get_skill

# Single source of truth: which registered skills' `run()` actually calls a
# `Backend.compute_*` method (as opposed to reporting `backend_used` on the
# strength of the run's configured default backend alone).
CALLS_BACKEND_MATRIX: dict[str, bool] = {
    "rmsd": True,
    "rmsf": True,
    "hbond": True,
    "gyrate": True,
    "pca": False,
    "fel": False,
    "end2end": False,
}


def test_every_registered_skill_has_calls_backend_matrix_entry() -> None:
    registered = set(all_skills())
    documented = set(CALLS_BACKEND_MATRIX)
    missing = registered - documented
    assert not missing, (
        f"registered skill(s) missing from CALLS_BACKEND_MATRIX: {', '.join(sorted(missing))}"
    )


def test_skill_calls_backend_matches_matrix() -> None:
    for name, expected in CALLS_BACKEND_MATRIX.items():
        if name not in all_skills():
            continue
        skill_cls = get_skill(name)
        assert skill_cls.calls_backend is expected, (
            f"{name}: expected calls_backend={expected}, got {skill_cls.calls_backend}"
        )
