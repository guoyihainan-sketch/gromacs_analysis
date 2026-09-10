---
name: hbond
summary: Hydrogen-bond count per frame with ranked donor-acceptor pairs
requires: []
produces: [timeseries, pair_rankings, table, plot]
validation: integration-tested
---

# hbond

Computes hydrogen-bond counts per frame using
`MDAnalysis.analysis.hydrogenbonds.HydrogenBondAnalysis`. Donors and
acceptors are guessed only inside `--selection` (default `all`, the whole
system — not the CA convention used by rmsd/rmsf, because CA atoms do not
hydrogen-bond). Pass `--selection protein` to exclude solvent–solvent
bonds. The topology must include charges and bonds (a `.tpr` or `.psf`); a
bare `.gro`/`.pdb` is rejected with a user-facing error before the analysis
runs. Distance (default 0.3 nm, MDAnalysis's 3.0 Å default) and angle
(default 150°, MDAnalysis default) cutoffs are configurable.
Reports the mean, max, min, and standard deviation of the per-frame series,
and the most frequent donor-acceptor residue pairs across the trajectory.

`--start` / `--stop` / `--stride` analyse a 0-based frame slice. Counts
are aligned to that sliced sequence; MDAnalysis's absolute frame column
is not used as a 0-based list index.

Run with `--demo` to try it against MDAnalysis's own bundled AdK test
trajectory, with no GROMACS installation and no user-supplied data required.
