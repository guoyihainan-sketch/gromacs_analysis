"""Bilingual README must document the PRD trial-path commands.

Expected command fragments are the public acceptance strings from the PRD
(§2 primary path / Definition of Done), not text copied out of README.md.
"""

from __future__ import annotations

from pathlib import Path

import pytest

# PRD §2 / DoD copy-paste commands. Literals are the independent source of truth.
_PRD_TRIAL_PATH_SUBSTRINGS = (
    "uv sync",
    "uv run gmxa doctor --data-dir",
    'uv run gmxa plan "',
    "uv run gmxa run rmsd --demo",
    'gmxa plan "check protein stability and flexible regions" --data-dir',
)

_REPO_ROOT = Path(__file__).resolve().parents[2]
_README_FILES = (
    _REPO_ROOT / "README.md",
    _REPO_ROOT / "README.zh.md",
)


@pytest.mark.parametrize(
    "readme_path",
    _README_FILES,
    ids=[path.name for path in _README_FILES],
)
def test_readme_documents_prd_trial_path(readme_path: Path) -> None:
    text = readme_path.read_text(encoding="utf-8")
    missing = [fragment for fragment in _PRD_TRIAL_PATH_SUBSTRINGS if fragment not in text]
    assert missing == [], f"{readme_path.name} missing PRD trial-path substrings: {missing}"
