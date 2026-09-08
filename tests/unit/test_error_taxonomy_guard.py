"""Guard test fixing ticket 03's invariant: no bad input's failure may
surface as `InternalError`. `InternalError` means "a framework invariant was
violated, never the user's fault" (`core/errors.py`); every row below is a
user or external-service mistake, so none of them may land there.

Each row is a *known* bad input, individually covered by its own more
detailed test elsewhere in the suite (see the docstring on each factory).
This table exists so that invariant is asserted in one place rather than as
an implicit side effect of ~10 unrelated tests happening to check an exit
code, and so a *future* bad-input path has an obvious place to add a row.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend
from gmx_agent.backends.resolution import resolve_run_backend
from gmx_agent.config.settings import Settings, load_settings
from gmx_agent.core.artifact import ArtifactStore
from gmx_agent.core.capability import Capability
from gmx_agent.core.errors import (
    BackendError,
    GmxAgentError,
    InternalError,
    LLMError,
    UserInputError,
)
from gmx_agent.core.skill import SkillContext
from gmx_agent.llm.client import generate
from gmx_agent.skills.fel.skill import FelParams, FelSkill
from gmx_agent.skills.pca.skill import PcaParams, PcaSkill
from gmx_agent.skills.registry import get_skill
from gmx_agent.skills.rmsd.skill import RmsdParams, RmsdSkill

pytest.importorskip("MDAnalysisTests")


@pytest.fixture(autouse=True)
def _isolate_config_layers(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(Path, "home", lambda: home)


def _ctx(tmp_path: Path) -> SkillContext:
    return SkillContext(
        backend=MDAnalysisBackend(),
        settings=Settings(),
        trace_id="test-trace",
        run_dir=tmp_path,
        artifacts=ArtifactStore(),
    )


def _nonexistent_input_path(tmp_path: Path) -> Callable[[], None]:
    """Covered in detail by
    test_cli_run_rmsd.py::test_run_rmsd_nonexistent_trajectory_path_gives_actionable_message_no_traceback.
    """

    def _run() -> None:
        RmsdSkill().run(
            _ctx(tmp_path),
            RmsdParams(
                trajectory=tmp_path / "missing.xtc",
                topology=tmp_path / "missing.psf",
            ),
        )

    return _run


def _invalid_selection_string(tmp_path: Path) -> Callable[[], None]:
    """Covered in detail by
    test_cli_run_rmsd.py::test_run_rmsd_bad_selection_syntax_is_actionable_user_error_with_trace_id.
    """

    def _run() -> None:
        RmsdSkill().run(_ctx(tmp_path), RmsdParams(demo=True, selection="totally not @@@ valid((("))

    return _run


def _fel_missing_second_projection_component(tmp_path: Path) -> Callable[[], None]:
    """Covered in detail by
    test_skill_fel.py::test_pca_with_one_component_raises_user_input_error_not_key_error.
    """

    def _run() -> None:
        ctx = _ctx(tmp_path)
        PcaSkill().run(ctx, PcaParams(demo=True, n_components=1))
        FelSkill().run(ctx, FelParams(demo=True))

    return _run


def _llm_returns_non_json(tmp_path: Path) -> Callable[[], None]:
    """Covered in detail by
    test_llm_client.py::test_generate_raises_llm_error_on_truncated_non_json_body.
    """

    def _run() -> None:
        def truncated_post(url: str, body: bytes, timeout: float) -> tuple[int, bytes]:
            return 200, b"<html>not json</html>"

        generate("prompt", settings=Settings(), http_post=truncated_post)

    return _run


def _unknown_skill_name(tmp_path: Path) -> Callable[[], None]:
    """Covered in detail by
    test_cli_skills.py::test_skills_show_unknown_name_is_actionable_user_error.
    """

    def _run() -> None:
        get_skill("does-not-exist")

    return _run


def _unknown_backend_name(tmp_path: Path) -> Callable[[], None]:
    """Covered in detail by test_backend_resolution.py (backend selector validation)."""

    def _run() -> None:
        resolve_run_backend(
            "not-a-real-backend",
            prefer_gmx=False,
            required_capabilities=frozenset({Capability.RMSD}),
        )

    return _run


def _corrupted_toml_config(tmp_path: Path) -> Callable[[], None]:
    """Covered in detail by
    test_config_settings.py::test_invalid_toml_syntax_names_the_project_file.
    """

    def _run() -> None:
        (Path.cwd() / "gmxa.toml").write_text("log_level = [unterminated\n", encoding="utf-8")
        load_settings()

    return _run


# name -> (factory, expected concrete error class)
BAD_INPUT_TABLE: dict[str, tuple[Callable[[Path], Callable[[], None]], type[GmxAgentError]]] = {
    "nonexistent input path": (_nonexistent_input_path, UserInputError),
    "invalid --selection syntax": (_invalid_selection_string, UserInputError),
    "fel --n-components 1 (missing pc2)": (
        _fel_missing_second_projection_component,
        UserInputError,
    ),
    "LLM returns non-JSON body": (_llm_returns_non_json, LLMError),
    "unknown skill name": (_unknown_skill_name, UserInputError),
    "unknown backend name": (_unknown_backend_name, BackendError),
    "corrupted TOML config": (_corrupted_toml_config, UserInputError),
}


@pytest.mark.parametrize("label", sorted(BAD_INPUT_TABLE))
def test_known_bad_input_never_classifies_as_internal_error(label: str, tmp_path: Path) -> None:
    factory, expected_cls = BAD_INPUT_TABLE[label]
    action = factory(tmp_path)

    with pytest.raises(GmxAgentError) as exc_info:
        action()

    assert not isinstance(exc_info.value, InternalError), (
        f"bad input {label!r} escaped as InternalError -- this is exactly the "
        "invariant this ticket exists to fix: a user/external-service mistake "
        "must never present as a framework bug."
    )
    actual_name = type(exc_info.value).__name__
    assert isinstance(exc_info.value, expected_cls), (
        f"bad input {label!r} raised {actual_name}, expected {expected_cls.__name__}"
    )


def test_bad_input_table_covers_all_seven_ticket_categories() -> None:
    assert len(BAD_INPUT_TABLE) == 7
