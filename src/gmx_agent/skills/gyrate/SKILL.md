---
name: gyrate
summary: Radius of gyration plus gyration-tensor eigenvalue square roots over time
requires: []
produces: [timeseries, table, plot]
validation: integration-tested
---

# gyrate

Computes the radius of gyration :math:`R_g` for each frame of a trajectory
using a project-local ``GyrateAnalysis`` class (MDAnalysis has no built-in
gyration analysis). Reports per-frame :math:`R_g` and three axis lengths
that are the square roots of the gyration-tensor eigenvalues, sorted
ascending, all in nm. Those ``axis1_nm`` / ``axis2_nm`` / ``axis3_nm``
values are not ``gmx gyrate`` ``Rgx``/``Rgy``/``Rgz`` (radii of gyration
about axes, typically reported descending). Summary metrics include the
mean, max, min, and standard deviation of :math:`R_g` and the
time-averaged gyration-tensor axis lengths.

`--start` / `--stop` / `--stride` keep a 0-based frame slice of the
per-frame series.

Run with `--demo` to try it against MDAnalysis's own bundled AdK test
trajectory, with no GROMACS installation and no user-supplied data required.
