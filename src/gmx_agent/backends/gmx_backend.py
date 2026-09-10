"""GROMACS subprocess backend for RMSD and RMSF.

Uses native ``gmx rms`` / ``gmx rmsf`` with index groups resolved by name.

Neither tool accepts a thread-count option -- ``-ntomp`` belongs to ``mdrun``
and a real GROMACS build exits non-zero on it. Set ``OMP_NUM_THREADS`` in the
subprocess environment if thread control is ever needed here.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

from gmx_agent.backends.base import (
    Backend,
    GyrateBackendResult,
    HbondBackendResult,
    RmsdBackendResult,
    RmsfBackendResult,
)
from gmx_agent.backends.gmx_selection import (
    approximate_selection_warning,
    rmsd_group_names,
    rmsf_group_name,
)
from gmx_agent.backends.gmx_subprocess import GmxCommandResult, run_gmx_command
from gmx_agent.backends.index_groups import (
    load_index_groups,
    resolve_group_index,
    sibling_index_file,
)
from gmx_agent.backends.mdanalysis_backend import MDAnalysisBackend
from gmx_agent.backends.xvg import parse_xvg_file
from gmx_agent.config.settings import Settings
from gmx_agent.core.capability import Capability
from gmx_agent.core.errors import BackendError, UserInputError

_logger = logging.getLogger(__name__)


def _warn_approximate_selection(selection: str) -> tuple[str, ...]:
    message = approximate_selection_warning(selection)
    if message is None:
        return ()
    _logger.warning(message)
    return (message,)


def _ndx_argv(topology: Path) -> list[str]:
    ndx = sibling_index_file(topology)
    if ndx is None:
        return []
    return ["-n", str(ndx)]


def _reject_frame_slice(*, start: int | None, stop: int | None, stride: int) -> None:
    if start is None and stop is None and stride == 1:
        return
    raise UserInputError(
        "The gmx backend does not support --start/--stop/--stride: "
        "gmx -b/-e are times in ps, not 0-based frame indices, and this "
        "path does not map frames onto time. Use --backend mdanalysis "
        "to slice by frame."
    )


class GmxBackend(Backend):
    name = "gmx"
    capabilities = frozenset({Capability.RMSD, Capability.RMSF})

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings

    def _run_gmx(self, args: list[str], *, stdin: str | None = None) -> GmxCommandResult:
        if self._settings is None:
            return run_gmx_command(args, stdin=stdin)
        return run_gmx_command(
            args,
            stdin=stdin,
            timeout_s=self._settings.gmx_timeout_s,
            capture_max_bytes=self._settings.gmx_capture_max_bytes,
            settings=self._settings,
        )

    def compute_rmsd(
        self,
        topology: Path,
        trajectory: Path,
        selection: str,
        *,
        frame_parallel: bool = False,
        n_workers: int | None = None,
        ref_frame: int = 0,
        start: int | None = None,
        stop: int | None = None,
        stride: int = 1,
    ) -> RmsdBackendResult:
        _reject_frame_slice(start=start, stop=stop, stride=stride)
        if ref_frame != 0:
            raise UserInputError(
                "The gmx backend cannot extract a trajectory frame as the RMSD "
                "reference; gmx rms always fits against the structure given to -s. "
                "Use --backend mdanalysis to set --ref-frame, or leave --ref-frame 0."
            )
        selection_warnings = _warn_approximate_selection(selection)
        fit_name, rmsd_name = rmsd_group_names(selection)
        groups = load_index_groups(topology)
        fit_index = resolve_group_index(fit_name, groups)
        rmsd_index = resolve_group_index(rmsd_name, groups)
        # `gmx rms` is single-threaded and takes no thread-count option; the
        # frame-parallel request is carried by the MDAnalysis path only.
        _ = (frame_parallel, n_workers)

        with tempfile.TemporaryDirectory(prefix="gmx-agent-rmsd-") as tmp:
            out_xvg = Path(tmp) / "rmsd.xvg"
            completed = self._run_gmx(
                [
                    "rms",
                    "-s",
                    str(topology),
                    "-f",
                    str(trajectory),
                    *_ndx_argv(topology),
                    "-o",
                    str(out_xvg),
                    "-xvg",
                    "none",
                ],
                stdin=f"{fit_index}\n{rmsd_index}\n",
            )
            if completed.returncode != 0 or not out_xvg.is_file():
                stderr = completed.stderr.strip() or completed.stdout.strip() or "unknown error"
                raise BackendError(f"gmx rms failed: {stderr}")

            series = parse_xvg_file(out_xvg)
            if not series.primary_y:
                raise BackendError("gmx rms produced an empty .xvg file")
            return RmsdBackendResult(rmsd_nm=list(series.primary_y), warnings=selection_warnings)

    def compute_rmsf(
        self,
        topology: Path,
        trajectory: Path,
        selection: str,
        *,
        frame_parallel: bool = False,
        n_workers: int | None = None,
        start: int | None = None,
        stop: int | None = None,
        stride: int = 1,
    ) -> RmsfBackendResult:
        _reject_frame_slice(start=start, stop=stop, stride=stride)
        _ = (frame_parallel, n_workers)
        selection_warnings = _warn_approximate_selection(selection)
        group_name = rmsf_group_name(selection)
        groups = load_index_groups(topology)
        group_index = resolve_group_index(group_name, groups)

        with tempfile.TemporaryDirectory(prefix="gmx-agent-rmsf-") as tmp:
            out_xvg = Path(tmp) / "rmsf.xvg"
            completed = self._run_gmx(
                [
                    "rmsf",
                    "-s",
                    str(topology),
                    "-f",
                    str(trajectory),
                    *_ndx_argv(topology),
                    "-o",
                    str(out_xvg),
                    "-res",
                    # Superpose each frame on the reference before measuring
                    # fluctuation, matching the MDAnalysis backend's AlignTraj
                    # step. Without it the two backends report different
                    # quantities for the same inputs.
                    "-fit",
                    "-xvg",
                    "none",
                ],
                stdin=f"{group_index}\n",
            )
            if completed.returncode != 0 or not out_xvg.is_file():
                stderr = completed.stderr.strip() or completed.stdout.strip() or "unknown error"
                raise BackendError(f"gmx rmsf failed: {stderr}")

            series = parse_xvg_file(out_xvg)
            if not series.primary_y:
                raise BackendError("gmx rmsf produced an empty .xvg file")

            # gmx rmsf -res writes (residue_number, rmsf_nm); x-axis is resid.
            resids = [int(round(value)) for value in series.x_values]
            return RmsfBackendResult(
                resids=resids, rmsf_nm=list(series.primary_y), warnings=selection_warnings
            )

    def compute_hbonds(
        self,
        topology: Path,
        trajectory: Path,
        *,
        selection: str = "all",
        distance_cutoff_nm: float = 0.3,
        angle_cutoff_deg: float = 150.0,
        top_n_pairs: int = 5,
        frame_parallel: bool = False,
        n_workers: int | None = None,
        start: int | None = None,
        stop: int | None = None,
        stride: int = 1,
    ) -> HbondBackendResult:
        _reject_frame_slice(start=start, stop=stop, stride=stride)
        _ = (
            topology,
            trajectory,
            selection,
            distance_cutoff_nm,
            angle_cutoff_deg,
            top_n_pairs,
            frame_parallel,
            n_workers,
        )
        raise BackendError("gmx backend does not implement hydrogen-bond analysis yet")

    def compute_gyrate(
        self,
        topology: Path,
        trajectory: Path,
        selection: str,
        *,
        frame_parallel: bool = False,
        n_workers: int | None = None,
        start: int | None = None,
        stop: int | None = None,
        stride: int = 1,
    ) -> GyrateBackendResult:
        _reject_frame_slice(start=start, stop=stop, stride=stride)
        _ = (topology, trajectory, selection, frame_parallel, n_workers)
        raise BackendError("gmx backend does not implement radius of gyration yet")

    def check_pbc(self, topology: Path, trajectory: Path, selection: str = "all") -> list[str]:
        # Reuse the MDAnalysis heuristic so PBC warnings are not silently skipped
        # on the gmx path.
        return MDAnalysisBackend().check_pbc(topology, trajectory, selection)
