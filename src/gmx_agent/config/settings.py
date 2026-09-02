"""Process-wide configuration, loaded via pydantic-settings.

Business code must never read `os.environ` directly (enforced by ticket 02's
boundary guard); it goes through this object instead. The full five-layer
precedence chain (CLI > env > project file > user file > code defaults) and
`gmxa config show` are ticket 07's. This ticket wires only two of those
layers -- environment variables and code defaults -- enough to run the tracer
bullet.
"""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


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
    workers: int = Field(
        default=1,
        ge=1,
        description=(
            "Default worker count for future parallel step execution (ticket 08); "
            "unused until then. Default: 1."
        ),
    )
