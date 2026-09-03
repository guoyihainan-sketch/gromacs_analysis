---
name: pca
summary: Principal component analysis with variance fractions and PC projections
requires: []
produces: [pca_variance, pca_projection, table, plot]
validation: integration-tested
---

# pca

Computes principal component analysis on a trajectory using
`MDAnalysis.analysis.pca.PCA`. Aligns coordinates to the mean structure,
fits the requested number of components, and reports per-component variance
contribution fractions plus cumulative variance. The first two principal
component projections are written as machine-readable artifacts for
downstream free-energy landscape analysis (ticket 15).

This analysis requires the full-trajectory mean structure to define the
covariance matrix, so it cannot be split into independent per-frame chunks
without passing intermediate sufficient statistics between workers.
`supports_frame_parallel` is therefore `False`; a caller that requests
frame-level parallel execution receives a warning and the skill runs
serially.

Run with `--demo` against MDAnalysis's bundled AdK test trajectory when no
user data is available.
