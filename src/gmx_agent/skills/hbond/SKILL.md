---
name: hbond
summary: Hydrogen-bond count per frame with ranked donor-acceptor pairs
requires: []
produces: [timeseries, pair_rankings, table, plot]
validation: integration-tested
---

# hbond

Computes hydrogen-bond counts per frame using
`MDAnalysis.analysis.hydrogenbonds.HydrogenBondAnalysis`, with configurable
donor-acceptor distance (default 0.3 nm, MDAnalysis's 3.0 Å default) and
donor-hydrogen-acceptor angle (default 150°, MDAnalysis default) cutoffs.
Reports the mean, max, min, and standard deviation of the per-frame series,
and the most frequent donor-acceptor residue pairs across the trajectory.

Run with `--demo` to try it against MDAnalysis's own bundled AdK test
trajectory, with no GROMACS installation and no user-supplied data required.
