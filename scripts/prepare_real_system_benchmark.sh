#!/usr/bin/env bash
# Run on the machine that already holds the MD trajectory (no need to copy data elsewhere).
# Produces a small benchmark bundle under ${GMXA_REAL_SYSTEM_DIR}/benchmarks/.
#
# Required env:
#   GMXA_REAL_SYSTEM_DIR  root directory for this system (created if missing)
#   GMXA_REAL_TOPOLOGY    input topology (.tpr preferred)
#   GMXA_REAL_TRAJECTORY  input trajectory (.xtc/.trr)
# Optional env:
#   GMXA_REAL_INDEX       path to .ndx (defaults to ${GMXA_REAL_SYSTEM_DIR}/index.ndx if present)
#   GMXA_DOWNSAMPLE_NFRAMES  target frame count (default 400)
set -euo pipefail

: "${GMXA_REAL_SYSTEM_DIR:?set GMXA_REAL_SYSTEM_DIR}"
: "${GMXA_REAL_TOPOLOGY:?set GMXA_REAL_TOPOLOGY}"
: "${GMXA_REAL_TRAJECTORY:?set GMXA_REAL_TRAJECTORY}"

GMX="${GMX:-gmx}"
NFRAMES="${GMXA_DOWNSAMPLE_NFRAMES:-400}"
OUT_DIR="${GMXA_REAL_SYSTEM_DIR}"
BENCH_DIR="${OUT_DIR}/benchmarks"
mkdir -p "${BENCH_DIR}"

DOWNSAMPLED="${OUT_DIR}/traj.downsampled.xtc"
if [[ ! -f "${DOWNSAMPLED}" ]]; then
  echo "Downsampling to ~${NFRAMES} frames..."
  "${GMX}" trjconv -s "${GMXA_REAL_TOPOLOGY}" -f "${GMXA_REAL_TRAJECTORY}" -o "${DOWNSAMPLED}" \
    -n "${GMXA_REAL_INDEX:-}" <<EOF
0
0
EOF
fi

echo "Running GROMACS reference benchmarks into ${BENCH_DIR}..."
echo -e "4\n4" | "${GMX}" rms -s "${GMXA_REAL_TOPOLOGY}" -f "${DOWNSAMPLED}" -o "${BENCH_DIR}/rmsd.xvg"
echo -e "4" | "${GMX}" rmsf -s "${GMXA_REAL_TOPOLOGY}" -f "${DOWNSAMPLED}" -o "${BENCH_DIR}/rmsf.xvg" -res
echo -e "4" | "${GMX}" gyrate -s "${GMXA_REAL_TOPOLOGY}" -f "${DOWNSAMPLED}" -o "${BENCH_DIR}/gyrate.xvg"

cat > "${OUT_DIR}/system.meta.toml" <<EOF
# Fill or edit after the run. Used by cross-backend parity tests (ticket 17).
trajectory = "${DOWNSAMPLED}"
topology = "${GMXA_REAL_TOPOLOGY}"
residue_count = TODO
atom_count = TODO
simulation_length_ns = TODO
timestep_ps = TODO
force_field = TODO
water_model = TODO
temperature_k = TODO
EOF

echo "Done. Set GMXA_REAL_SYSTEM_DIR=${OUT_DIR} and run:"
echo "  uv run pytest tests/integration/test_real_system_cross_backend.py -m requires_data -q"
