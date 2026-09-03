---
name: gyrate
summary: Radius of gyration with principal-axis components over time
requires: []
produces: [timeseries, table, plot]
validation: integration-tested
---

# gyrate

Computes the radius of gyration :math:`R_g` for each frame of a trajectory
using a project-local ``GyrateAnalysis`` class (MDAnalysis has no built-in
gyration analysis). Reports per-frame :math:`R_g` and the three principal-axis
components derived from the gyration tensor (square roots of its sorted
eigenvalues), all in nm. Summary metrics include the mean, max, min, and
standard deviation of :math:`R_g` and the time-averaged principal-axis
components.

Run with `--demo` to try it against MDAnalysis's own bundled AdK test
trajectory, with no GROMACS installation and no user-supplied data required.
