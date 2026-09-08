---
name: end2end
summary: End-to-end distance between first and last atom in the selection
requires: []
produces: [timeseries, table, plot]
validation: integration-tested
---

# end2end

Computes the distance between the first and last atom in an MDAnalysis
selection for every frame (default: alpha carbons). Reports mean, max, min,
and std of the per-frame series (nm) and the frame count.

Run with `--demo` to try it against MDAnalysis's own bundled AdK test
trajectory, with no GROMACS installation and no user-supplied data required.
