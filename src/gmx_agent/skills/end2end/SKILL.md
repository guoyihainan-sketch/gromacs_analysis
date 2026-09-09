---
name: end2end
summary: End-to-end distance between selection-order endpoints or true chain termini
requires: []
produces: [timeseries, table, plot]
validation: integration-tested
---

# end2end

Computes the per-frame distance between two atoms from an MDAnalysis
selection (default: alpha carbons). `--mode selection_endpoints` (the
default) uses the first and last atom in selection order, which on a single
chain ordered by atom index is approximately N-to-C CA. `--mode termini`
sorts the selected atoms by segid then resid and takes those chain ends,
which is the scientifically named measurement on multi-chain or reordered
topologies.

Reports mean, max, min, and std of the per-frame series (nm) and the frame
count. The bundled AdK `--demo` path uses the default mode so its historical
distance_mean is unchanged.

Run with `--demo` to try it against MDAnalysis's own bundled AdK test
trajectory, with no GROMACS installation and no user-supplied data required.
