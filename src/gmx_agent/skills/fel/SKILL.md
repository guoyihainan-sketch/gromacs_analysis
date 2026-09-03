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

Run with `--demo` against MDAnalysis's bundled AdK test trajectory when no
user data is available; the CLI automatically runs `pca` first.
