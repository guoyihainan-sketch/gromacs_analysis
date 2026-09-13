"""Preflight environment checks used by ``gmxa doctor``.

Runs before LLM / GROMACS work so missing tools or unreadable data directories
do not burn tokens on an obviously broken setup. The Ollama probe is injected
so this module never imports ``gmx_agent.llm``.
"""

from __future__ import annotations

import importlib.util
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from gmx_agent.backends.gmx_subprocess import gmx_executable, gmx_version, probe_gmx_available
from gmx_agent.config.settings import Settings
from gmx_agent.core.data_discovery import DataDirInventory, inventory_data_dir
from gmx_agent.core.errors import UserInputError


class CheckStatus(StrEnum):
    OK = "ok"
    WARN = "warn"
    FAIL = "fail"
    SKIP = "skip"


@dataclass(frozen=True)
class DoctorCheck:
    name: str
    status: CheckStatus
    detail: str


@dataclass(frozen=True)
class DoctorReport:
    checks: tuple[DoctorCheck, ...]
    inventory: DataDirInventory | None = None

    @property
    def failed(self) -> bool:
        return any(check.status is CheckStatus.FAIL for check in self.checks)

    def format_text(self) -> str:
        lines: list[str] = ["gmx-agent doctor"]
        for check in self.checks:
            lines.append(f"  [{check.status.value}] {check.name}: {check.detail}")
        if self.inventory is not None:
            lines.append("data discovery:")
            for line in self.inventory.summary_lines():
                lines.append(f"  {line}")
        return "\n".join(lines)


def _check_package() -> DoctorCheck:
    spec = importlib.util.find_spec("gmx_agent")
    if spec is None:
        return DoctorCheck(
            name="package",
            status=CheckStatus.FAIL,
            detail="gmx_agent is not importable; run `uv sync` from the repo root",
        )
    return DoctorCheck(
        name="package",
        status=CheckStatus.OK,
        detail="gmx_agent is importable",
    )


def _check_uv() -> DoctorCheck:
    if shutil.which("uv") is None:
        return DoctorCheck(
            name="uv",
            status=CheckStatus.WARN,
            detail="uv not on PATH; install uv from https://docs.astral.sh/uv/ and run `uv sync`",
        )
    return DoctorCheck(name="uv", status=CheckStatus.OK, detail="uv is on PATH")


def _check_gromacs() -> DoctorCheck:
    executable = gmx_executable()
    if executable is None or not probe_gmx_available():
        return DoctorCheck(
            name="gromacs",
            status=CheckStatus.WARN,
            detail=(
                "gmx/gmx_mpi not available; default MDAnalysis backend still works. "
                "Install GROMACS on the analysis host when you need --backend gmx"
            ),
        )
    version = gmx_version() or "unknown version"
    return DoctorCheck(
        name="gromacs",
        status=CheckStatus.OK,
        detail=f"{executable} ({version})",
    )


def _check_run_root(settings: Settings) -> DoctorCheck:
    root = settings.run_root.expanduser()
    try:
        root.mkdir(parents=True, exist_ok=True)
        probe = root / ".gmxa-doctor-write-probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
    except OSError as exc:
        return DoctorCheck(
            name="run_root",
            status=CheckStatus.FAIL,
            detail=f"cannot write under {root}: {exc}",
        )
    return DoctorCheck(name="run_root", status=CheckStatus.OK, detail=f"writable: {root}")


def _check_data_dir(data_dir: Path) -> tuple[DoctorCheck, DataDirInventory]:
    inventory = inventory_data_dir(data_dir)
    if not inventory.topologies or not inventory.trajectories:
        missing: list[str] = []
        if not inventory.topologies:
            missing.append("topology")
        if not inventory.trajectories:
            missing.append("trajectory")
        return (
            DoctorCheck(
                name="data_dir",
                status=CheckStatus.WARN,
                detail=(
                    f"{inventory.data_dir} is readable but missing {', '.join(missing)} "
                    "candidates for automatic pairing"
                ),
            ),
            inventory,
        )
    return (
        DoctorCheck(
            name="data_dir",
            status=CheckStatus.OK,
            detail=(
                f"{inventory.data_dir}: {len(inventory.topologies)} topology, "
                f"{len(inventory.trajectories)} trajectory, "
                f"{len(inventory.indexes)} index"
            ),
        ),
        inventory,
    )


def run_doctor(
    settings: Settings,
    *,
    data_dir: Path | None = None,
    strict: bool = False,
    ollama_check: Callable[[Settings], DoctorCheck],
) -> DoctorReport:
    """Collect environment checks. ``strict`` turns WARN into FAIL for exit code."""
    checks: list[DoctorCheck] = [
        _check_package(),
        _check_uv(),
        _check_gromacs(),
        ollama_check(settings),
        _check_run_root(settings),
    ]
    inventory: DataDirInventory | None = None
    if data_dir is not None:
        try:
            data_check, inventory = _check_data_dir(data_dir)
            checks.append(data_check)
        except UserInputError as exc:
            checks.append(DoctorCheck(name="data_dir", status=CheckStatus.FAIL, detail=str(exc)))
    if strict:
        checks = [
            DoctorCheck(check.name, CheckStatus.FAIL, check.detail)
            if check.status is CheckStatus.WARN
            else check
            for check in checks
        ]
    return DoctorReport(checks=tuple(checks), inventory=inventory)


__all__ = [
    "CheckStatus",
    "DoctorCheck",
    "DoctorReport",
    "run_doctor",
]
