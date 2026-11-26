#!/bin/sh
# Double-click to play the recompiled Manhunt (opens in Terminal, then the game window).
#
# Keyboard: WASD move (left stick), IJKL camera (right stick), arrow keys D-pad,
# X or Space = Cross, C or Esc = Circle, Z = Square, V = Triangle,
# Q = L1, E = R1, Left Shift = L2, Right Shift = R2, Enter = Start, Tab = Select.
# A connected game controller works too.
# G changes the picture: soft (like a TV, the default), smooth (strongest edge
# smoothing), sharp. PS2X_SMOOTH=0/1/2 picks the starting one.
#
# PS2X_SKIP_MOVIES=1 skips the intro movies.
#
# It runs recomp/play/ps2EntryRunner: a copy of the last build Claude verified,
# which later rebuilds don't touch (a running game can crash if its program
# file is rebuilt underneath it). Claude updates that copy after each check.
#
# Each session's output is saved in recomp/sessions/ (the five newest are kept).
# If something goes wrong, note roughly when: the log shows what the game was
# doing then (a freeze leaves "[stall]" lines).
ROOT=$(cd "$(dirname "$0")" && pwd)
RUNNER="$ROOT/recomp/play/ps2EntryRunner"
[ -x "$RUNNER" ] || RUNNER="$ROOT/PS2Recomp/out/build/ps2xRuntime/ps2EntryRunner"
cd "$ROOT/recomp/game" || exit 1

# Back up the memory card before every session, as recomp/cards/auto-<date>
# (the ten newest are kept). "tools/card.sh list" shows them, and
# "tools/card.sh load NAME" (with the game closed) brings one back.
CARDS="$ROOT/recomp/cards"
if [ -d "$ROOT/recomp/game/mc0" ]; then
    if "$ROOT/tools/card.sh" save "auto-$(date +%Y%m%d_%H%M%S)" >/dev/null 2>&1; then
        echo "Memory card backed up (recomp/cards)"
    fi
    ls -1d "$CARDS"/auto-2* 2>/dev/null | sort -r | tail -n +11 | while read -r old; do
        case "$old" in "$CARDS"/auto-2*) rm -rf "$old" ;; esac
    done
fi

LOGS="$ROOT/recomp/sessions"
mkdir -p "$LOGS"
ls -1t "$LOGS"/play_*.log 2>/dev/null | tail -n +5 | while read -r old; do rm -f "$old"; done
LOG="$LOGS/play_$(date +%Y%m%d_%H%M%S).log"
echo "Build: $(cat "$ROOT/recomp/play/BUILD.txt" 2>/dev/null || echo unknown)"
echo "Recording this session to $LOG"
# script (part of macOS) records the output while the game still sees a terminal.
exec /usr/bin/script -q "$LOG" "$RUNNER" "$ROOT/recomp/game/SLUS_208.27" "$ROOT/Manhunt.iso"
