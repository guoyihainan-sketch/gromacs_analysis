"""i18n catalog symmetry, translate(), and resolve_locale() tests."""

from __future__ import annotations

import locale

import pytest
from pydantic import ValidationError

from gmx_agent.config.settings import Settings
from gmx_agent.core.errors import InternalError
from gmx_agent.core.i18n import (
    _STRINGS_EN,
    _STRINGS_ZH,
    Locale,
    resolve_locale,
    translate,
)


def test_catalog_keys_are_symmetric() -> None:
    assert set(_STRINGS_EN) ^ set(_STRINGS_ZH) == set()


@pytest.mark.parametrize("catalog_locale", [(Locale.EN, _STRINGS_EN), (Locale.ZH, _STRINGS_ZH)])
def test_translate_every_key_returns_non_empty_string(
    catalog_locale: tuple[Locale, dict[str, str]],
) -> None:
    loc, catalog = catalog_locale
    for key in catalog:
        result = translate(key, loc)
        assert isinstance(result, str)
        assert result


def test_translate_missing_key_raises_internal_error() -> None:
    with pytest.raises(InternalError):
        translate("definitely-not-a-real-key", Locale.EN)


def test_resolve_locale_explicit_en() -> None:
    assert resolve_locale(Settings(lang="en")) is Locale.EN


def test_resolve_locale_explicit_zh() -> None:
    assert resolve_locale(Settings(lang="zh")) is Locale.ZH


def test_settings_lang_rejects_uppercase_at_construction() -> None:
    with pytest.raises(ValidationError):
        Settings.model_validate({"lang": "EN"})
    with pytest.raises(ValidationError):
        Settings.model_validate({"lang": "ZH"})


def test_resolve_locale_auto_detects_zh(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(locale, "getlocale", lambda: ("zh_CN", "UTF-8"))
    assert resolve_locale(Settings(lang="auto")) is Locale.ZH


def test_resolve_locale_auto_detects_en(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(locale, "getlocale", lambda: ("en_US", "UTF-8"))
    assert resolve_locale(Settings(lang="auto")) is Locale.EN


def test_resolve_locale_auto_falls_back_to_en_on_detection_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _raise() -> tuple[str | None, str | None]:
        raise RuntimeError("locale unavailable")

    monkeypatch.setattr(locale, "getlocale", _raise)
    assert resolve_locale(Settings(lang="auto")) is Locale.EN
