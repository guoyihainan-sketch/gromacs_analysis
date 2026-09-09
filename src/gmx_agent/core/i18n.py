"""User-facing CLI string catalogs and locale resolution.

Explicit ``Settings.lang`` wins over system locale detection; when ``lang`` is
``auto`` (or unrecognized), ``locale.getlocale()`` selects Chinese when the
detected tag starts with ``zh``, otherwise English. Detection failures also
fall back to English so misconfigured hosts still get readable output.
"""

from __future__ import annotations

import locale
from enum import StrEnum

from gmx_agent.config.settings import Settings
from gmx_agent.core.errors import InternalError

_STRINGS_EN: dict[str, str] = {
    "run.backend_label": "backend",
    "run.backend_requested": "requested backend: {requested} (using {resolved})",
    "run.cache_hit_suffix": ", cache hit",
    "run.result_line": "{skill} ({backend} {backend_label}, {duration_s:.3f}s{cache_note})",
    "run.metrics_table_column_name": "Metric",
    "run.metrics_table_column_value": "Value",
    "run.warning_prefix": "warning:",
    "run.run_directory": "run directory: {run_dir}",
    "run.failed_steps": "failed step(s): {steps}",
    "run.blocked_steps": "blocked step(s): {steps}",
    "run.ok_steps": "ok step(s): {steps}",
    "run.status_running": "Running {n} step(s)...",
    "run.status_step_running": "Running {skill}...",
    "run.status_step_done": "Finished {skill}",
    "run.interrupted": ("Interrupted. Resume with: gmxa run ... --resume {run_dir}"),
}

_STRINGS_ZH: dict[str, str] = {
    "run.backend_label": "后端",
    "run.backend_requested": "请求的后端：{requested}（实际使用 {resolved}）",
    "run.cache_hit_suffix": "，缓存命中",
    "run.result_line": "{skill} ({backend} {backend_label}, {duration_s:.3f}s{cache_note})",
    "run.metrics_table_column_name": "指标",
    "run.metrics_table_column_value": "数值",
    "run.warning_prefix": "警告：",
    "run.run_directory": "运行目录：{run_dir}",
    "run.failed_steps": "失败步骤：{steps}",
    "run.blocked_steps": "阻塞步骤：{steps}",
    "run.ok_steps": "成功步骤：{steps}",
    "run.status_running": "正在运行 {n} 个步骤...",
    "run.status_step_running": "正在运行 {skill}...",
    "run.status_step_done": "已完成 {skill}",
    "run.interrupted": "已中断。可执行 gmxa run ... --resume {run_dir} 继续。",
}


class Locale(StrEnum):
    EN = "en"
    ZH = "zh"


_CATALOGS: dict[Locale, dict[str, str]] = {
    Locale.EN: _STRINGS_EN,
    Locale.ZH: _STRINGS_ZH,
}


def translate(key: str, locale_value: Locale, **kwargs: object) -> str:
    catalog = _CATALOGS[locale_value]
    if key not in catalog:
        raise InternalError(f"missing i18n key {key!r} for locale {locale_value.value!r}")
    template = catalog[key]
    if kwargs:
        return template.format(**kwargs)
    return template


def resolve_locale(settings: Settings) -> Locale:
    lang = settings.lang.lower()
    if lang == "en":
        return Locale.EN
    if lang == "zh":
        return Locale.ZH
    try:
        detected = locale.getlocale()[0]
    except Exception:
        return Locale.EN
    if detected is not None and detected.lower().startswith("zh"):
        return Locale.ZH
    return Locale.EN
