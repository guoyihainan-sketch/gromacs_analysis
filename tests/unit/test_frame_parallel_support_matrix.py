"""Guard test: skill declarations and MDAnalysis backend support stay aligned."""

from __future__ import annotations

from MDAnalysis.analysis import rms
from MDAnalysis.analysis.hydrogenbonds import HydrogenBondAnalysis

from gmx_agent.backends.gyrate_analysis import GyrateAnalysis
from gmx_agent.skills.registry import all_skills, get_skill

# Single source of truth for expected frame-parallel support per registered skill.
FRAME_PARALLEL_SUPPORT_MATRIX: dict[str, bool] = {
    "rmsd": True,
    "rmsf": False,
    "hbond": True,
    "gyrate": True,
    "pca": False,
    "fel": False,
    "end2end": False,
}


def test_every_registered_skill_has_matrix_entry() -> None:
    registered = set(all_skills())
    documented = set(FRAME_PARALLEL_SUPPORT_MATRIX)
    missing = registered - documented
    assert not missing, (
        f"registered skill(s) missing from FRAME_PARALLEL_SUPPORT_MATRIX: "
        f"{', '.join(sorted(missing))}"
    )


def test_every_registered_skill_declares_supports_frame_parallel_on_the_class() -> None:
    undeclared = [
        name
        for name, skill_cls in all_skills().items()
        if "supports_frame_parallel" not in skill_cls.__dict__
    ]
    assert undeclared == [], (
        "registered skill(s) inherit supports_frame_parallel instead of declaring it: "
        + ", ".join(sorted(undeclared))
    )


def test_skill_supports_frame_parallel_matches_matrix() -> None:
    for name, expected in FRAME_PARALLEL_SUPPORT_MATRIX.items():
        if name not in all_skills():
            continue
        skill_cls = get_skill(name)
        assert skill_cls.supports_frame_parallel is expected, (
            f"{name}: expected supports_frame_parallel={expected}, "
            f"got {skill_cls.supports_frame_parallel}"
        )


def test_parallel_capable_analysis_classes_declare_multiprocessing_backend() -> None:
    for cls in (rms.RMSD, HydrogenBondAnalysis, GyrateAnalysis):
        backends = cls.get_supported_backends()
        assert "multiprocessing" in backends, (
            f"{cls.__name__}.get_supported_backends()={backends!r} must include 'multiprocessing'"
        )
