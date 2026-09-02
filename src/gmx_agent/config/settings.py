"""Process-wide configuration, loaded via pydantic-settings.

Business code must never read `os.environ` directly (enforced by ticket 02's
boundary guard); it goes through this object instead. The full five-layer
precedence chain (CLI > env > project file > user file > code defaults) and
`gmxa config show` are ticket 07's. This ticket wires only two of those
layers -- environment variables and code defaults -- enough to run the tracer
bullet.

`load_settings()` is the seam callers should use instead of `Settings()`
directly: it translates pydantic's `ValidationError` into an actionable,
single-line `UserInputError` naming the environment variable the user
actually set, the same "translate at the boundary where the library is
already imported" pattern used for MDAnalysis in `backends/mdanalysis_backend`.
That translation belongs here, not at the call site, because the env prefix
it needs (`model_config["env_prefix"]`) is this model's own knowledge.
"""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path

from pydantic import Field, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from gmx_agent.core.errors import UserInputError


class LogLevel(StrEnum):
    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"


def _default_log_file() -> Path:
    return Path.home() / ".gmx-agent" / "gmx-agent.log"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="GMXA_", extra="ignore")

    log_level: LogLevel = Field(
        default=LogLevel.INFO,
        description="Minimum level written to the log file and shown on the terminal.",
    )
    log_file: Path = Field(
        default_factory=_default_log_file,
        description="Path to the JSON-lines log file. Default: ~/.gmx-agent/gmx-agent.log.",
    )
    default_backend: str = Field(
        default="mdanalysis",
        description=(
            "Compute backend a skill runs on when it does not pin one. Default: "
            "'mdanalysis', the only backend that requires no external binaries."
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


def _env_var_name(field_name: str) -> str:
    # pydantic-settings matches env vars case-insensitively as
    # env_prefix + field_name; every Settings field today is a flat scalar,
    # so `error["loc"][0]` is reliably that field's own name (never a nested
    # path). Uppercased purely for display, matching the convention used in
    # this project's README/help text for how to set an env var.
    env_prefix = str(Settings.model_config.get("env_prefix", ""))
    return f"{env_prefix}{field_name}".upper()


def _describe_validation_error(exc: ValidationError) -> str:
    """One line of prose per malformed setting, naming the env var, not the
    pydantic field name -- and never pydantic's own rendered `str(exc)`,
    which carries an error-code URL and internal type/input_type debug noise
    a user has no use for.
    """
    descriptions = []
    for error in exc.errors():
        field_name = str(error["loc"][0]) if error["loc"] else "<unknown>"
        env_var = _env_var_name(field_name)
        descriptions.append(f"{env_var}={error['input']!r}: {error['msg']}")
    return "Invalid configuration - " + "; ".join(descriptions)


def load_settings() -> Settings:
    """Construct `Settings`, translating a raw `ValidationError` into an
    actionable `UserInputError`. Must not depend on logging: this can run
    before `configure_logging()`, or be the very reason it never runs.
    """
    try:
        return Settings()
    except ValidationError as exc:
        raise UserInputError(_describe_validation_error(exc)) from exc
