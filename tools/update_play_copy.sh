#!/bin/sh
# Copies the current build to recomp/play/ (what play_manhunt.command runs) and
# records which engine commit it is. Run only after the build has been checked.
# APFS clone (cp -c): no extra disk space. Refuses while the play copy is running.
set -e
ROOT=$(cd "$(dirname "$0")/.." && pwd)
# Matched by the executable at the start of a command line: pgrep -f also
# matched any shell whose command merely mentioned the path.
if ps -axo command | grep -q "^$ROOT/recomp/play/ps2EntryRunner"; then
    echo "The play copy is running; not replacing it now." >&2
    exit 1
fi
mkdir -p "$ROOT/recomp/play"
cp -c "$ROOT/PS2Recomp/out/build/ps2xRuntime/ps2EntryRunner" "$ROOT/recomp/play/ps2EntryRunner.new"
mv "$ROOT/recomp/play/ps2EntryRunner.new" "$ROOT/recomp/play/ps2EntryRunner"
COMMIT=$(git -C "$ROOT/PS2Recomp" describe --always --dirty)
echo "engine $COMMIT, copied $(date '+%Y-%m-%d %H:%M')" > "$ROOT/recomp/play/BUILD.txt"
cat "$ROOT/recomp/play/BUILD.txt"
