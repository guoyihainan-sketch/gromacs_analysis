---
name: rmsf
summary: Per-residue RMS fluctuation with automatic flexible-region detection
requires: []
produces: [per_residue, table, plot]
validation: integration-tested
---

# rmsf

Computes per-residue root-mean-square fluctuation (RMSF) on the given atom
selection (default: alpha carbons only, one atom per residue). Every frame is
least-squares superposed onto the reference over that same selection first, so
the reported numbers are internal flexibility and not whole-body translation
and rotation.

The reference differs by backend, and this is a real difference in the numbers:

| Backend | Reference | Fit | Residue pooling |
|---|---|---|---|
| `mdanalysis` | frame 0 of the trajectory (`AlignTraj` onto the first frame, then `rms.RMSF`) | `AlignTraj(..., in_memory=True)` | mass-weighted RMS of per-atom RMSF (`sqrt(sum(m v^2) / sum(m))`) |
| `gmx` | the structure passed as `-s`, i.e. the topology (`gmx rmsf`) | `-fit` | `gmx rmsf -res` (the same mass-weighted reduction) |

A one-atom-per-residue selection such as the default `protein and name CA`
makes pooling a no-op. On a multi-atom residue the two backends now answer
the same pooling question; they still disagree when the fit reference above
differs.

`--start` / `--stop` / `--stride` restrict which frames enter the
superposition and the RMSF average (0-based Python slice). The gmx
backend rejects a non-default slice (`-b/-e` are times, not frames).

Reports the mean, max, min, and standard deviation of the per-residue series
(all in nm), the residue count, and the contiguous residue ranges whose RMSF
sits at or above the 75th percentile by default -- the "flexible regions" --
using the same judgement rule as the legacy project's `find_flexible_regions`.

Run with `--demo` to try it against MDAnalysis's own bundled AdK test
trajectory, with no GROMACS installation and no user-supplied data required.
