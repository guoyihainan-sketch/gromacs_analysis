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
sorts the selected atoms by segid then resid and takes the lexsort first
and last atoms. On a single chain that is N-to-C. On more than one segid
it is first-chain N to last-chain C (an inter-chain distance); the skill
keeps those endpoints and emits a warning.

`--start` / `--stop` / `--stride` keep a 0-based frame slice of the
distance series.

Reports mean, max, min, and std of the per-frame series (nm) and the frame
count. The bundled AdK `--demo` path uses the default mode so its historical
distance_mean is unchanged.

When the trajectory carries a periodic box, distances default to the
minimum-image convention (`--minimum-image`, the CLI default). That keeps
cross-box pairs from looking like they span most of the cell, but it also
caps a stretched chain at half the box. `--no-minimum-image` reports the
raw Cartesian separation instead. If a minimum-image distance is near or
beyond half the shortest box edge, the skill emits a warning.

Run with `--demo` to try it against MDAnalysis's own bundled AdK test
trajectory, with no GROMACS installation and no user-supplied data required.
