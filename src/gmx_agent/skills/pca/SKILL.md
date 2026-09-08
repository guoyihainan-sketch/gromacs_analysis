---
name: pca
summary: Principal component analysis with variance fractions and PC projections
requires: []
produces: [pca_variance, pca_projection, table, plot]
validation: integration-tested
---

# pca

Computes principal component analysis on a trajectory using
`MDAnalysis.analysis.pca.PCA`. Every frame is first least-squares superposed
onto the **first frame** over the analysed selection (`gmx covar` fits by
default too); pass `--no-align` to skip that and let rigid-body translation
and rotation into the covariance matrix. The requested number of components
is then fitted and reported as per-component variance contribution fractions
plus cumulative variance. The first two principal component projections are
written as machine-readable artifacts for downstream free-energy landscape
analysis (ticket 15).

The superposition is applied to the coordinates themselves (loaded with
`in_memory=True`) rather than via `PCA(align=True)`, because
`PCA.transform` re-reads the trajectory without aligning it: the projection
artifact would otherwise still carry the rigid-body motion the fit removed.

This analysis requires the full-trajectory mean structure to define the
covariance matrix, so it cannot be split into independent per-frame chunks
without passing intermediate sufficient statistics between workers.
`supports_frame_parallel` is therefore `False`; a caller that requests
frame-level parallel execution receives a warning and the skill runs
serially.

Run with `--demo` against MDAnalysis's bundled AdK test trajectory when no
user data is available.
