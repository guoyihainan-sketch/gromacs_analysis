---
name: rmsd
summary: Root-mean-square deviation of a trajectory against its first frame
requires: []
produces: [timeseries, table, plot]
validation: integration-tested
---

# rmsd

Computes root-mean-square deviation (RMSD) of each trajectory frame against
the first frame, using `MDAnalysis.analysis.rms.RMSD` on the given atom
selection (default: alpha carbons only). Reports the mean, max, min, and
standard deviation of the per-frame series (all in nm), the frame count, and
a simple plateau-based convergence judgement.

Run with `--demo` to try it against MDAnalysis's own bundled AdK test
trajectory, with no GROMACS installation and no user-supplied data required.
