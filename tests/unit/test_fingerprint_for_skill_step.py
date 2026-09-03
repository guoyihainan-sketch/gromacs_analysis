"""Consolidated step-fingerprint entry point (ticket 33 item 2)."""

from __future__ import annotations

from gmx_agent.backends.registry import resolve_backend
from gmx_agent.core.fingerprint import fingerprint_for_skill_step
from gmx_agent.skills.fel.skill import FelParams
from gmx_agent.skills.gyrate.skill import GyrateParams
from gmx_agent.skills.hbond.skill import HbondParams
from gmx_agent.skills.pca.skill import PcaParams
from gmx_agent.skills.registry import get_skill
from gmx_agent.skills.rmsd.skill import RmsdParams
from gmx_agent.skills.rmsf.skill import RmsfParams

_BACKEND = resolve_backend("mdanalysis")

_DEMO_GOLDEN = {
    "rmsd": "c2d91c07e1aaf6e7b6209125fa35b4e342b1b1f0f2a51f4e9888a47ec715cf7a",
    "rmsf": "6af4e12d39949b7132028b5d64f6fd304e5816faedfb01e67d3fcb51ecd95caf",
    "hbond": "bcf79540f50ed6527976b6373e417ca85a6178dec82bf7002eb4e882255f04e0",
    "gyrate": "c2d91c07e1aaf6e7b6209125fa35b4e342b1b1f0f2a51f4e9888a47ec715cf7a",
    "pca": "549ce9bac1a3003f8e0e3c670631cb235499863eec9034695471f8fa4b882fff",
    "fel": "84625cf9e388999cf8ce2a5b940833fb274bb3c382eb05c9ad0599c0c3949edb",
}

_FEL_WITH_PCA = "00c3329bf0f76c4a55daee116ec159a1b0c3ca324f725aa66e8ef3ab8281e661"


def test_demo_fingerprints_match_pre_refactor_golden_values() -> None:
    cases = [
        ("rmsd", RmsdParams(demo=True)),
        ("rmsf", RmsfParams(demo=True)),
        ("hbond", HbondParams(demo=True)),
        ("gyrate", GyrateParams(demo=True)),
        ("pca", PcaParams(demo=True)),
        ("fel", FelParams(demo=True)),
    ]
    for name, params in cases:
        skill_cls = get_skill(name)
        fingerprint, input_files = fingerprint_for_skill_step(
            skill_cls,
            params,
            backend_name=_BACKEND.name,
        )
        assert fingerprint == _DEMO_GOLDEN[name]
        assert len(input_files) == 2


def test_fel_folds_upstream_pca_fingerprint() -> None:
    pca_cls = get_skill("pca")
    pca_fp, _ = fingerprint_for_skill_step(
        pca_cls,
        PcaParams(demo=True),
        backend_name=_BACKEND.name,
    )
    fel_cls = get_skill("fel")
    fel_fp, _ = fingerprint_for_skill_step(
        fel_cls,
        FelParams(demo=True),
        backend_name=_BACKEND.name,
        upstream_fingerprints={"pca": pca_fp},
    )
    assert fel_fp == _FEL_WITH_PCA
    assert fel_fp != _DEMO_GOLDEN["fel"]
