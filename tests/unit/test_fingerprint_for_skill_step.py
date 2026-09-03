"""Consolidated step-fingerprint entry point (ticket 33 item 2).

Behavioral-equivalence checks, not hardcoded golden hashes: the demo
trajectory bundled with `MDAnalysisTests` is a real file on disk, so its
`mtime_ns` (part of `InputFile` identity, see `core/fingerprint.py`) varies
with when/where the package was installed -- pinning a literal hex digest
here would make this test fail on every fresh `uv sync` (a different
machine, CI, or even a local venv rebuild). Instead we assert that
`fingerprint_for_skill_step` produces the exact same value as manually
driving the lower-level `describe_inputs()` + `compute_step_fingerprint()`
seam it wraps -- that equivalence is what "consolidated, not reimplemented"
means, and it holds in any environment.
"""

from __future__ import annotations

from gmx_agent.backends.registry import resolve_backend
from gmx_agent.core.fingerprint import compute_step_fingerprint, fingerprint_for_skill_step
from gmx_agent.skills.fel.skill import FelParams
from gmx_agent.skills.gyrate.skill import GyrateParams
from gmx_agent.skills.hbond.skill import HbondParams
from gmx_agent.skills.pca.skill import PcaParams
from gmx_agent.skills.registry import get_skill
from gmx_agent.skills.rmsd.skill import RmsdParams
from gmx_agent.skills.rmsf.skill import RmsfParams

_BACKEND = resolve_backend("mdanalysis")

_DEMO_CASES = [
    ("rmsd", RmsdParams(demo=True)),
    ("rmsf", RmsfParams(demo=True)),
    ("hbond", HbondParams(demo=True)),
    ("gyrate", GyrateParams(demo=True)),
    ("pca", PcaParams(demo=True)),
    ("fel", FelParams(demo=True)),
]


def test_demo_fingerprints_match_manually_assembled_reference() -> None:
    for name, params in _DEMO_CASES:
        skill_cls = get_skill(name)
        fingerprint, input_files = fingerprint_for_skill_step(
            skill_cls,
            params,
            backend_name=_BACKEND.name,
        )

        # Reference computed by hand from the same lower-level seam, so this
        # is a same-process equivalence check rather than a pinned literal.
        reference_inputs = skill_cls().describe_inputs(params, strict_hash=False)
        reference = compute_step_fingerprint(
            input_files=reference_inputs,
            params=params,
            skill_version=skill_cls.version,
            backend_name=_BACKEND.name,
        )

        assert fingerprint == reference
        assert len(input_files) == 2
        assert len(fingerprint) == 64


def test_demo_fingerprint_is_stable_across_repeated_calls() -> None:
    for name, params in _DEMO_CASES:
        skill_cls = get_skill(name)
        first, _ = fingerprint_for_skill_step(skill_cls, params, backend_name=_BACKEND.name)
        second, _ = fingerprint_for_skill_step(skill_cls, params, backend_name=_BACKEND.name)
        assert first == second


def test_fel_folds_upstream_pca_fingerprint() -> None:
    pca_cls = get_skill("pca")
    pca_fp, _ = fingerprint_for_skill_step(
        pca_cls,
        PcaParams(demo=True),
        backend_name=_BACKEND.name,
    )
    fel_cls = get_skill("fel")
    fel_fp_without_upstream, _ = fingerprint_for_skill_step(
        fel_cls,
        FelParams(demo=True),
        backend_name=_BACKEND.name,
    )
    fel_fp_with_upstream, _ = fingerprint_for_skill_step(
        fel_cls,
        FelParams(demo=True),
        backend_name=_BACKEND.name,
        upstream_fingerprints={"pca": pca_fp},
    )

    # Folding the (non-empty) upstream fingerprint in must change the value;
    # otherwise a `pca` change would silently fail to invalidate `fel`'s
    # cached result (the bug the batch-review fix closed).
    assert fel_fp_with_upstream != fel_fp_without_upstream

    # And it must be the *upstream pca fingerprint specifically* that moves
    # the needle: swapping in a different upstream value changes the result
    # again, deterministically.
    fel_fp_with_different_upstream, _ = fingerprint_for_skill_step(
        fel_cls,
        FelParams(demo=True),
        backend_name=_BACKEND.name,
        upstream_fingerprints={"pca": pca_fp[::-1]},
    )
    assert fel_fp_with_different_upstream != fel_fp_with_upstream
