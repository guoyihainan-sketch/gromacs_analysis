"""Process-wide configuration, loaded via pydantic-settings.

Business code must never read `os.environ` directly (enforced by the
boundary guard); it goes through this object instead.

Five-layer precedence, highest first: CLI > environment > project file
(`./gmxa.toml`) > user file (`~/.gmx-agent/gmxa.toml`) > code defaults.

`load_settings()` is the seam callers should use instead of `Settings()`
directly: it merges the five layers and translates pydantic's
`ValidationError` into an actionable, single-line `UserInputError`
attributed to the layer that supplied the bad value. That translation
belongs here, not at the call site. Must not depend on logging: this can
run before `configure_logging()`, or be the very reason it never runs.
"""

from __future__ import annotations

import difflib
import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from gmx_agent.core.errors import UserInputError

PROJECT_CONFIG_FILENAME = "gmxa.toml"
USER_CONFIG_DIRNAME = ".gmx-agent"
USER_CONFIG_FILENAME = "gmxa.toml"
ENV_PREFIX = "GMXA_"
TOOL_RESULT_MAX_BYTES_DEFAULT = 65_536


class LogLevel(StrEnum):
    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"


class ConfigLayer(StrEnum):
    CLI = "cli"
    ENVIRONMENT = "environment"
    PROJECT = "project"
    USER = "user"
    DEFAULTS = "defaults"


def _default_log_file() -> Path:
    return Path.home() / USER_CONFIG_DIRNAME / "gmx-agent.log"


def project_config_path() -> Path:
    return Path.cwd() / PROJECT_CONFIG_FILENAME


def user_config_path() -> Path:
    return Path.home() / USER_CONFIG_DIRNAME / USER_CONFIG_FILENAME


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix=ENV_PREFIX, extra="ignore")

    log_level: LogLevel = Field(
        default=LogLevel.INFO,
        description="Minimum level written to the log file and shown on the terminal.",
    )
    log_file: Path = Field(
        default_factory=_default_log_file,
        description="Path to the JSON-lines log file. Default: ~/.gmx-agent/gmx-agent.log.",
    )
    log_file_max_bytes: int = Field(
        default=10_000_000,
        gt=0,
        description=(
            "Log file size in bytes that triggers rotation. Default: 10_000_000 (~10 MB), "
            "a reasonable cap for a JSON-lines log nobody configures by hand."
        ),
    )
    log_file_backup_count: int = Field(
        default=5,
        ge=0,
        description=("Number of rotated log files to keep alongside the active one. Default: 5."),
    )
    default_backend: Literal["mdanalysis", "gmx", "auto"] = Field(
        default="mdanalysis",
        description=(
            "Compute backend a skill runs on when it does not pin one: "
            "'mdanalysis', 'gmx', or 'auto'. Default: 'mdanalysis', the only "
            "backend that requires no external binaries. 'auto' is resolved "
            "through resolve_run_backend (same as gmxa run/plan/chat/benchmark)."
        ),
    )
    run_root: Path = Field(
        default=Path("runs"),
        description=(
            "Directory under which each `gmxa run <skill>` invocation creates its own "
            "timestamped run directory. Default: 'runs', relative to the current working "
            "directory, so a project's run directories live next to it for diffing. An "
            "absolute default would also violate the project's no-hardcoded-absolute-path "
            "boundary rule."
        ),
    )
    llm_base_url: str = Field(
        default="http://127.0.0.1:11434",
        description=(
            "Base URL of the local Ollama HTTP API used by optional LLM features. "
            "Default: http://127.0.0.1:11434 (Ollama's default listen address)."
        ),
    )
    llm_model: str = Field(
        default="llama3.2",
        description=("Model name passed to Ollama for optional LLM features. Default: 'llama3.2'."),
    )
    llm_probe_timeout_s: float = Field(
        default=2.0,
        description=(
            "Seconds to wait when probing Ollama availability before treating the "
            "service as absent. Default: 2.0."
        ),
    )
    llm_generate_timeout_s: float = Field(
        default=60.0,
        gt=0,
        description=(
            "Seconds to wait for a single Ollama /api/generate request. Default: 60.0. "
            "Worst-case generate wall time is roughly (llm_generate_retry_count + 1) times "
            "this value plus retry backoff."
        ),
    )
    llm_generate_retry_count: int = Field(
        default=2,
        ge=0,
        description=(
            "Number of retries after the first failed generate attempt for transient "
            "errors (connection failure, timeout, HTTP 5xx). HTTP 4xx is never retried. "
            "Default: 2."
        ),
    )
    llm_generate_retry_base_s: float = Field(
        default=0.5,
        gt=0,
        description=(
            "Base interval in seconds for generate retry exponential backoff. Default: 0.5."
        ),
    )
    llm_interpretation_timeout_s: float = Field(
        default=15.0,
        gt=0,
        description=(
            "Hard wall-clock seconds for optional report interpretation after a "
            "successful analysis. Default: 15.0. A timeout or any other model "
            "failure becomes a report warning; the run still exits 0."
        ),
    )
    llm_probe_cache_ttl_s: float = Field(
        default=30.0,
        ge=0,
        description=(
            "Seconds to cache the result of an Ollama availability probe before "
            "re-probing. Default: 30.0. Set to 0 to disable caching."
        ),
    )
    llm_probe_circuit_failure_threshold: int = Field(
        default=3,
        gt=0,
        description=(
            "Consecutive probe failures before the availability circuit opens and "
            "short-circuits further probes. Default: 3."
        ),
    )
    llm_probe_circuit_open_s: float = Field(
        default=60.0,
        gt=0,
        description=(
            "Seconds to keep the availability circuit open after the failure threshold "
            "is reached. Default: 60.0."
        ),
    )
    react_max_duration_s: float = Field(
        default=900.0,
        gt=0,
        description=(
            "Maximum wall-clock seconds for a ReAct loop before forced stop. "
            "Default: 900.0 (15 minutes)."
        ),
    )
    llm_tags_path: str = Field(
        default="api/tags",
        description=(
            "HTTP path appended to llm_base_url for the Ollama model-list probe. "
            "Default: 'api/tags'."
        ),
    )
    lang: Literal["en", "zh", "auto"] = Field(
        default="auto",
        description=(
            "UI language: 'en', 'zh', or 'auto' (follow the system locale, "
            "falling back to English). Applies to `gmxa run` chrome and to the "
            "shared run path used by `plan` / `chat` interrupt strings. Default: "
            "'auto'. Override via GMXA_LANG (exact case), gmxa.toml, or "
            "`gmxa --set lang=...`."
        ),
    )
    llm_prompt_token_budget: int = Field(
        default=2000,
        gt=0,
        description=(
            "Approximate token budget for composed LLM prompts (catalog + "
            "request + history). Default: 2000."
        ),
    )
    prefer_gmx: bool = Field(
        default=False,
        description=(
            "When backend selection is 'auto', prefer the GROMACS (gmx) backend when it "
            "is installed and implements the requested capabilities. Default: False, "
            "keeping MDAnalysis as the default compute path."
        ),
    )
    gmx_timeout_s: int = Field(
        default=600,
        gt=0,
        description=(
            "Seconds before a GROMACS subprocess invocation is terminated. Default: 600. "
            "Narrower than orchestrator step timeout (--step-timeout); set step timeout "
            "wider than this value so gmx failures surface here first."
        ),
    )
    gmx_capture_max_bytes: int = Field(
        default=1_048_576,
        gt=0,
        description=(
            "Maximum UTF-8 bytes retained from each gmx stdout/stderr stream; excess "
            "output is truncated while preserving head and tail. Default: 1_048_576 (1 MiB)."
        ),
    )
    tool_result_max_bytes: int = Field(
        default=TOOL_RESULT_MAX_BYTES_DEFAULT,
        gt=0,
        description=(
            "Maximum UTF-8 bytes of a serialized tool-result envelope. Default: 65536, "
            "under typical MCP/LLM tool-result budgets while large enough for metrics "
            "and artifact path refs for all seven demo skills. Over-limit payloads are "
            "clipped with a warning pointing at run_dir."
        ),
    )
    step_timeout_s: float | None = Field(
        default=None,
        description=(
            "Maximum seconds each skill step may run before StepTimeoutError. "
            "None (default) means no per-step limit. Enforced in-process via "
            "SIGALRM and, when pooled, also as a parent future deadline. "
            "Overridden by the --step-timeout CLI flag when set."
        ),
    )
    real_system_dir: Path | None = Field(
        default=None,
        description=(
            "Optional path to a real-system benchmark bundle for gmx↔MDAnalysis parity tests. "
            "When unset, those tests skip. Set via GMXA_REAL_SYSTEM_DIR on the server "
            "that already holds the trajectory (no need to copy data to your laptop)."
        ),
    )

    @field_validator("log_file", "run_root", "real_system_dir", mode="before")
    @classmethod
    def _expand_user_paths(cls, value: object) -> object:
        if value is None:
            return value
        if isinstance(value, str):
            return Path(value).expanduser()
        if isinstance(value, Path):
            return value.expanduser()
        return value


@dataclass(frozen=True)
class SettingSource:
    layer: str
    origin: str


@dataclass(frozen=True)
class ResolvedSettings:
    settings: Settings
    sources: dict[str, SettingSource]


def _code_defaults() -> dict[str, Any]:
    return {
        name: field.get_default(call_default_factory=True)
        for name, field in Settings.model_fields.items()
    }


def _env_var_name(field_name: str) -> str:
    return f"{ENV_PREFIX}{field_name}".upper()


def _read_env_layer() -> dict[str, tuple[str, str]]:
    """field_name -> (env var name as set, raw value)."""
    wanted = {_env_var_name(name): name for name in Settings.model_fields}
    found: dict[str, tuple[str, str]] = {}
    for key, value in os.environ.items():
        field_name = wanted.get(key)
        if field_name is not None:
            found[field_name] = (key, value)
    return found


def _read_toml_file(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        with path.open("rb") as handle:
            loaded = tomllib.load(handle)
    except tomllib.TOMLDecodeError as exc:
        raise UserInputError(f"Invalid configuration - {path} is not valid TOML: {exc}") from exc
    if not isinstance(loaded, dict):
        raise UserInputError(
            f"Invalid configuration - {path} must contain a TOML table at the top level"
        )
    unknown = sorted(key for key in loaded if key not in Settings.model_fields)
    if unknown:
        known = list(Settings.model_fields)
        parts: list[str] = []
        for key in unknown:
            matches = difflib.get_close_matches(key, known, n=1)
            if matches:
                parts.append(f"{key} (did you mean {matches[0]!r}?)")
            else:
                parts.append(str(key))
        raise UserInputError(f"Invalid configuration - {path} unknown setting " + ", ".join(parts))
    return dict(loaded)


def _validate_mapping(data: dict[str, Any]) -> Settings:
    # Supply every field so BaseSettings does not re-apply the environment
    # on top of a partial mapping (which would mis-attribute errors).
    return Settings.model_validate({**_code_defaults(), **data})


def _describe_validation_error(
    exc: ValidationError, *, layer: ConfigLayer, origin_for: dict[str, str]
) -> str:
    """One line of prose per malformed setting, naming the layer it came
    from -- never pydantic's own rendered `str(exc)`, which carries an
    error-code URL and internal type/input_type debug noise.
    """
    descriptions = []
    for error in exc.errors():
        field_name = str(error["loc"][0]) if error["loc"] else "<unknown>"
        origin = origin_for.get(field_name, origin_for.get("<layer>", layer.value))
        if layer is ConfigLayer.ENVIRONMENT:
            label = f"{origin}={error['input']!r}"
        elif layer is ConfigLayer.CLI:
            label = f"CLI {field_name}={error['input']!r}"
        elif layer is ConfigLayer.DEFAULTS:
            label = f"code default {field_name}={error['input']!r}"
        else:
            label = f"{origin} key {field_name}={error['input']!r}"
        descriptions.append(f"{label}: {error['msg']}")
    return "Invalid configuration - " + "; ".join(descriptions)


def _validate_layer(
    data: dict[str, Any], *, layer: ConfigLayer, origin_for: dict[str, str]
) -> None:
    if not data:
        return
    try:
        _validate_mapping(data)
    except ValidationError as exc:
        raise UserInputError(
            _describe_validation_error(exc, layer=layer, origin_for=origin_for)
        ) from exc


def resolve_settings(*, cli_overrides: Mapping[str, Any] | None = None) -> ResolvedSettings:
    """Merge the five layers and record which layer supplied each field."""
    defaults = _code_defaults()
    _validate_layer(
        defaults,
        layer=ConfigLayer.DEFAULTS,
        origin_for={name: "code" for name in defaults},
    )

    user_path = user_config_path()
    user_values = _read_toml_file(user_path)
    _validate_layer(
        user_values,
        layer=ConfigLayer.USER,
        origin_for={name: str(user_path) for name in user_values},
    )

    project_path = project_config_path()
    project_values = _read_toml_file(project_path)
    _validate_layer(
        project_values,
        layer=ConfigLayer.PROJECT,
        origin_for={name: str(project_path) for name in project_values},
    )

    env_found = _read_env_layer()
    env_values = {name: raw for name, (_var, raw) in env_found.items()}
    _validate_layer(
        env_values,
        layer=ConfigLayer.ENVIRONMENT,
        origin_for={name: var for name, (var, _raw) in env_found.items()},
    )

    cli_values = dict(cli_overrides) if cli_overrides else {}
    unknown = sorted(name for name in cli_values if name not in Settings.model_fields)
    if unknown:
        raise UserInputError("Invalid configuration - CLI unknown setting " + ", ".join(unknown))
    _validate_layer(
        cli_values,
        layer=ConfigLayer.CLI,
        origin_for={name: "cli" for name in cli_values},
    )

    merged = dict(defaults)
    sources = {name: SettingSource(ConfigLayer.DEFAULTS, "code") for name in defaults}
    for name, value in user_values.items():
        merged[name] = value
        sources[name] = SettingSource(ConfigLayer.USER, str(user_path))
    for name, value in project_values.items():
        merged[name] = value
        sources[name] = SettingSource(ConfigLayer.PROJECT, str(project_path))
    for name, (var, raw) in env_found.items():
        merged[name] = raw
        sources[name] = SettingSource(ConfigLayer.ENVIRONMENT, var)
    for name, value in cli_values.items():
        merged[name] = value
        sources[name] = SettingSource(ConfigLayer.CLI, name)

    try:
        settings = _validate_mapping(merged)
    except ValidationError as exc:
        raise UserInputError(
            _describe_validation_error(
                exc, layer=ConfigLayer.DEFAULTS, origin_for={"<layer>": "merged"}
            )
        ) from exc
    return ResolvedSettings(settings=settings, sources=sources)


def load_settings(*, cli_overrides: Mapping[str, Any] | None = None) -> Settings:
    """Construct `Settings` from the five-layer chain, translating a raw
    `ValidationError` into an actionable `UserInputError`.
    """
    return resolve_settings(cli_overrides=cli_overrides).settings
