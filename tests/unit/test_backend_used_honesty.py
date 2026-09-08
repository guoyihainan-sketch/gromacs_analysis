"""Guard: `Skill.calls_backend` must match whether `run()` calls `compute_*`.

`pca`, `fel`, and `end2end` declare `calls_backend = False`; the others call
a backend `compute_*` method. This is not a dict-vs-dict check.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend
from gmx_agent.config.settings import Settings
from gmx_agent.core.artifact import ArtifactStore
from gmx_agent.core.skill import Skill, SkillContext
from gmx_agent.skills.registry import all_skills, get_skill


def _wrap_compute_methods(backend: MDAnalysisBackend) -> list[str]:
    recorded: list[str] = []
    for name in dir(backend):
        if not name.startswith("compute_"):
            continue
        original = getattr(backend, name)

        def _proxy(
            *args: object,
            method_name: str = name,
            impl: Any = original,
            **kwargs: object,
        ) -> Any:
            recorded.append(method_name)
            return impl(*args, **kwargs)

        setattr(backend, name, _proxy)
    return recorded


def _skill_ctx(tmp_path: Path, backend: MDAnalysisBackend) -> SkillContext:
    return SkillContext(
        backend=backend,
        settings=Settings(),
        trace_id="backend-used-honesty",
        run_dir=tmp_path,
        artifacts=ArtifactStore(),
    )


def _run_demo_skill(
    skill_cls: type[Skill[Any]],
    ctx: SkillContext,
) -> None:
    params_model = skill_cls.Params
    if "demo" in params_model.model_fields:
        skill_cls().run(ctx, params_model(demo=True))
        return
    skill_cls().run(ctx, params_model())


def test_calls_backend_matches_actual_compute_invocations(tmp_path: Path) -> None:
    backend = MDAnalysisBackend()
    recorded = _wrap_compute_methods(backend)
    ctx = _skill_ctx(tmp_path, backend)

    for name, skill_cls in sorted(all_skills().items()):
        if skill_cls.requires:
            continue
        recorded.clear()
        _run_demo_skill(skill_cls, ctx)
        assert bool(recorded) is skill_cls.calls_backend, (
            f"{name}: calls_backend={skill_cls.calls_backend} but compute_* calls={recorded}"
        )

    fel_cls = get_skill("fel")
    recorded.clear()
    _run_demo_skill(fel_cls, ctx)
    assert bool(recorded) is fel_cls.calls_backend, (
        f"fel: calls_backend={fel_cls.calls_backend} but compute_* calls={recorded}"
    )
