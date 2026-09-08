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
plateau-based convergence judgement.

The reference differs by backend, and this is a real difference in the numbers:

| Backend | Reference | Weighting |
|---|---|---|
| `mdanalysis` | frame 0 of the trajectory (`MDAnalysis.analysis.rms.RMSD`) | `weights="mass"` |
| `gmx` | the structure passed as `-s`, i.e. the topology (`gmx rms`) | `-mw yes`, GROMACS's default |

Run with `--demo` to try it against MDAnalysis's own bundled AdK test
trajectory, with no GROMACS installation and no user-supplied data required.
