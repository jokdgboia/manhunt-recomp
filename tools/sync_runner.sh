#!/bin/sh
# Copy freshly generated C++ from recomp/ghidra/output into the runner sources,
# touching only files whose contents changed. The recompiler rewrites every
# file; copying timestamps too (rsync -a) would make the build recompile all
# ~2,400 batches even when one function changed.
# Usage: sh tools/sync_runner.sh      (prints the files it changed)
set -e
ROOT=$(cd "$(dirname "$0")/.." && pwd)
OUT="$ROOT/recomp/ghidra/output"
RT="$ROOT/PS2Recomp/ps2xRuntime"
rsync -r --checksum --itemize-changes --include='*.cpp' --exclude='*' "$OUT/" "$RT/src/runner/" | grep '^>' || true
rsync -r --checksum --itemize-changes "$OUT/ps2_recompiled_functions.h" "$OUT/ps2_recompiled_stubs.h" "$RT/include/" | grep '^>' || true
