---
name: rmsf
summary: Per-residue RMS fluctuation with automatic flexible-region detection
requires: []
produces: [per_residue, table, plot]
validation: integration-tested
---

# rmsf

Computes per-residue root-mean-square fluctuation (RMSF) on the given atom
selection (default: alpha carbons only, one atom per residue). Every frame is
least-squares superposed onto the reference structure over that same selection
first, so the reported numbers are internal flexibility and not whole-body
translation and rotation: the MDAnalysis backend runs
`MDAnalysis.analysis.align.AlignTraj` before `MDAnalysis.analysis.rms.RMSF`,
and the gmx backend passes `-fit` to `gmx rmsf`. Reports the mean, max, min, and
standard deviation of the per-residue series (all in nm), the residue
count, and the contiguous residue ranges whose RMSF sits at or above the
75th percentile by default -- the "flexible regions" -- using the same
judgement rule as the legacy project's `find_flexible_regions`.

Run with `--demo` to try it against MDAnalysis's own bundled AdK test
trajectory, with no GROMACS installation and no user-supplied data required.
