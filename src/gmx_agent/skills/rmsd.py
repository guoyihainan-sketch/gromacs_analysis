"""RMSD skill: root-mean-square deviation of a trajectory against its first frame.

The tracer bullet for the whole framework -- see ticket 03. `--demo` runs
against MDAnalysis's own bundled AdK test trajectory so the command works
with no GROMACS, no Ollama, and no user-supplied data.
"""

from __future__ import annotations

import statistics
import time
from pathlib import Path

from pydantic import BaseModel, Field

from gmx_agent.core.capability import Capability
from gmx_agent.core.errors import UserInputError
from gmx_agent.core.skill import Skill, SkillContext, SkillResult, SkillStatus
from gmx_agent.skills.registry import register

# Plateau heuristic for "has RMSD converged": compare the coefficient of
# variation (std/mean) of the second half of the trajectory against this
# threshold. This is a simple, documented heuristic, not a rigorous
# convergence test -- a fuller treatment is out of scope for this ticket.
CONVERGENCE_COEFFICIENT_OF_VARIATION_THRESHOLD = 0.1


class RmsdParams(BaseModel):
    trajectory: Path | None = Field(
        default=None,
        description=(
            "Path to the trajectory file (e.g. .dcd/.xtc). Required unless --demo is "
            "set. Default: None, since there is no sensible trajectory to guess."
        ),
    )
    topology: Path | None = Field(
        default=None,
        description=(
            "Path to the topology file (e.g. .psf/.gro/.pdb) describing the same "
            "system as --trajectory. Required unless --demo is set. Default: None."
        ),
    )
    demo: bool = Field(
        default=False,
        description=(
            "Run against the bundled MDAnalysis AdK test trajectory (from the "
            "optional MDAnalysisTests package) instead of --trajectory/--topology. "
            "Default: False, so real data is used whenever it is supplied."
        ),
    )
    selection: str = Field(
        default="protein and name CA",
        description=(
            "MDAnalysis atom selection string used to compute RMSD. Default: "
            "'protein and name CA', the alpha-carbon-backbone convention used in "
            "MDAnalysis's own RMSD user-guide tutorial."
        ),
    )


def _require_existing_trajectory_files(topology: Path, trajectory: Path) -> None:
    for cli_flag, path in (("--topology", topology), ("--trajectory", trajectory)):
        if not path.exists():
            raise UserInputError(
                f"{cli_flag} file not found: {path}. Check the path, or pass --demo to "
                "run against the bundled MDAnalysis sample trajectory instead."
            )


def _resolve_demo_files() -> tuple[Path, Path]:
    try:
        from MDAnalysis.tests.datafiles import DCD, PSF
    except ImportError as exc:
        raise UserInputError(
            "The --demo dataset requires the optional 'MDAnalysisTests' package, "
            "which is not installed. Install it with `uv sync --group test`, or "
            "supply --trajectory and --topology to analyse your own data."
        ) from exc
    return Path(PSF), Path(DCD)


def _is_converged(rmsd_nm: list[float]) -> bool:
    tail = rmsd_nm[len(rmsd_nm) // 2 :]
    if not tail:
        return False
    tail_mean = statistics.fmean(tail)
    if tail_mean == 0:
        return True
    tail_std = statistics.pstdev(tail) if len(tail) > 1 else 0.0
    return (tail_std / tail_mean) < CONVERGENCE_COEFFICIENT_OF_VARIATION_THRESHOLD


@register
class RmsdSkill(Skill):
    name = "rmsd"
    description = "Root-mean-square deviation of a trajectory against its first frame."
    produces = ("rmsd_mean", "rmsd_max", "rmsd_min", "rmsd_std", "n_frames", "rmsd_converged")
    Params = RmsdParams
    required_capabilities = frozenset({Capability.RMSD})

    def run(self, ctx: SkillContext, params: BaseModel) -> SkillResult:
        assert isinstance(params, RmsdParams)
        start = time.monotonic()

        if params.demo:
            topology, trajectory = _resolve_demo_files()
        else:
            if params.trajectory is None or params.topology is None:
                raise UserInputError(
                    "Both --trajectory and --topology are required unless --demo is set."
                )
            topology, trajectory = params.topology, params.trajectory
            _require_existing_trajectory_files(topology, trajectory)

        backend_result = ctx.backend.compute_rmsd(
            topology=topology, trajectory=trajectory, selection=params.selection
        )
        rmsd_nm = backend_result.rmsd_nm
        n_frames = len(rmsd_nm)

        metrics = {
            "rmsd_mean": statistics.fmean(rmsd_nm),
            "rmsd_max": max(rmsd_nm),
            "rmsd_min": min(rmsd_nm),
            "rmsd_std": statistics.pstdev(rmsd_nm) if n_frames > 1 else 0.0,
            "n_frames": float(n_frames),
            "rmsd_converged": 1.0 if _is_converged(rmsd_nm) else 0.0,
        }
        units = {
            "rmsd_mean": "nm",
            "rmsd_max": "nm",
            "rmsd_min": "nm",
            "rmsd_std": "nm",
            "n_frames": "count",
            "rmsd_converged": "bool",
        }

        return SkillResult(
            skill=self.name,
            status=SkillStatus.OK,
            metrics=metrics,
            units=units,
            warnings=[],
            duration_s=time.monotonic() - start,
            backend_used=ctx.backend.name,
            cache_hit=False,
        )
