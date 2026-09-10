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
histogram over PC1/PC2, converts occupancies to free energies via
`F = -RT ln(p/p_max)` (already zero at the most-occupied cell), and labels
connected basins within `--above-minimum-kj-mol` of that global minimum
(default: 2 RT at `--temperature-k`).

`--bins` defaults to `None`: the grid uses
`clamp(int(sqrt(n_frames)/2), 10, 60)` so a short trajectory is not painted
onto a 100×100 histogram of isolated frames. An explicit `--bins` is kept
as given (minimum 2). The skill warns on the result when
`n_frames < bins²/10`, or when auto bins clamp to 10 because `n_frames` is
small.

The grid is indexed `[pc1][pc2]` throughout: `free_energy_kj_mol` and
`basin_labels` in `free_energy_grid.json`, the `(pc1_nm, pc2_nm,
free_energy_kj_mol)` triples in `free_energy_grid.csv`, and the contour plot
all describe the same cell for the same pair of coordinates.

`--start` / `--stop` / `--stride` filter the PCA projection by the
absolute `frame_index` values pca wrote, so dropping an equilibration
window changes occupancy and `n_basins`. If pca already applied the same
slice, the stored indices still match and the points are not sliced twice.

Run with `--demo` against MDAnalysis's bundled AdK test trajectory when no
user data is available; the CLI automatically runs `pca` first.
