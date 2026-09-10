---
name: rmsd
summary: Mass-weighted root-mean-square deviation against a reference structure
requires: []
produces: [timeseries, table, plot]
validation: integration-tested
---

# rmsd

Computes the **mass-weighted** root-mean-square deviation (RMSD) of each
trajectory frame against a reference structure, on the given atom selection
(default: alpha carbons only, where mass weighting makes no difference because
every selected atom is a carbon). Reports the mean, max, min, and standard
deviation of the per-frame series (all in nm), the frame count, and a simple
plateau-based convergence judgement. The `converged` metric is true when the
coefficient of variation (population std / mean) of the trailing window is
strictly below `convergence_cv_threshold` (default 0.1). The window is the
last `convergence_tail_fraction` of frames (default 0.5, i.e. the second
half). A tail shorter than two frames, or a tail mean at or below 1e-8 nm,
is reported as not converged and a warning that convergence was not assessed.
This is a documented heuristic, not a rigorous equilibration test.

The reference differs by backend, and this is a real difference in the numbers:

| Backend | Reference | Weighting |
|---|---|---|
| `mdanalysis` | trajectory frame `ref_frame` (default 0; `MDAnalysis.analysis.rms.RMSD`) | `weights="mass"` |
| `gmx` | the structure passed as `-s`, i.e. the topology (`gmx rms`); non-zero `ref_frame` is rejected | `-mw yes`, GROMACS's default |

`--start` / `--stop` / `--stride` keep a 0-based frame slice (Python
semantics: inclusive start, exclusive stop) so an equilibration window can
be dropped before the convergence heuristic sees the series. The gmx
backend rejects a non-default slice because `gmx rms -b/-e` are times,
not frame indices.

Run with `--demo` to try it against MDAnalysis's own bundled AdK test
trajectory, with no GROMACS installation and no user-supplied data required.
