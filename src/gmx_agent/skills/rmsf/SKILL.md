---
name: rmsf
summary: Per-residue RMS fluctuation with automatic flexible-region detection
requires: []
produces: [per_residue, table, plot]
validation: integration-tested
---

# rmsf

Computes per-residue root-mean-square fluctuation (RMSF) using
`MDAnalysis.analysis.rms.RMSF` on the given atom selection (default: alpha
carbons only, one atom per residue). Reports the mean, max, min, and
standard deviation of the per-residue series (all in nm), the residue
count, and the contiguous residue ranges whose RMSF sits at or above the
75th percentile by default -- the "flexible regions" -- using the same
judgement rule as the legacy project's `find_flexible_regions`.

Run with `--demo` to try it against MDAnalysis's own bundled AdK test
trajectory, with no GROMACS installation and no user-supplied data required.
