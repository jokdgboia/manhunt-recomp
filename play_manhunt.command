#!/bin/sh
# Double-click to play the recompiled Manhunt (opens in Terminal, then the game window).
#
# Keyboard: WASD move (left stick), IJKL camera (right stick), arrow keys D-pad,
# X or Space = Cross, C or Esc = Circle, Z = Square, V = Triangle,
# Q = L1, E = R1, Left Shift = L2, Right Shift = R2, Enter = Start, Tab = Select.
# A connected game controller works too.
#
# PS2X_SKIP_MOVIES=1 skips the intro movies.
#
# It runs recomp/play/ps2EntryRunner: a copy of the last build Claude verified,
# which later rebuilds don't touch (a running game can crash if its program
# file is rebuilt underneath it). Claude updates that copy after each check.
ROOT=$(cd "$(dirname "$0")" && pwd)
RUNNER="$ROOT/recomp/play/ps2EntryRunner"
[ -x "$RUNNER" ] || RUNNER="$ROOT/PS2Recomp/out/build/ps2xRuntime/ps2EntryRunner"
cd "$ROOT/recomp/game" || exit 1
exec "$RUNNER" "$ROOT/recomp/game/SLUS_208.27" "$ROOT/Manhunt.iso"
