---
name: fel
summary: Free-energy landscape from PCA projections with basin detection
requires: [pca]
produces: [free_energy_grid, table, plot]
validation: integration-tested
---

# fel

Computes a two-dimensional free-energy surface from the first two principal
component projections produced by the `pca` skill. Builds an equal-width
histogram over PC1/PC2, converts occupancies to free energies via the
Boltzmann relation at a configurable temperature, and labels connected
low-energy basins.

The grid is indexed `[pc1][pc2]` throughout: `free_energy_kj_mol` and
`basin_labels` in `free_energy_grid.json`, the `(pc1_nm, pc2_nm,
free_energy_kj_mol)` triples in `free_energy_grid.csv`, and the contour plot
all describe the same cell for the same pair of coordinates.

Run with `--demo` against MDAnalysis's bundled AdK test trajectory when no
user data is available; the CLI automatically runs `pca` first.
