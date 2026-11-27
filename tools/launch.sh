#!/bin/sh
# Starts the recompiled Manhunt: backs up the memory card, sets up the
# controls file, records the session log, then runs the play copy.
#
#   tools/launch.sh             log to recomp/sessions/ only (the Mac app)
#   tools/launch.sh --terminal  also show the output in this terminal
#                               (play_manhunt.command)
#
# MANHUNT_ROOT may name the project folder; otherwise it is the folder above
# this script.
ROOT=${MANHUNT_ROOT:-$(cd "$(dirname "$0")/.." && pwd)}
RUNNER="$ROOT/recomp/play/ps2EntryRunner"
[ -x "$RUNNER" ] || RUNNER="$ROOT/PS2Recomp/out/build/ps2xRuntime/ps2EntryRunner"
if [ ! -x "$RUNNER" ] || [ ! -f "$ROOT/Manhunt.iso" ] || [ ! -f "$ROOT/recomp/game/SLUS_208.27" ]; then
    echo "Manhunt: the game files were not found in $ROOT" >&2
    if [ "$1" != "--terminal" ]; then
        /usr/bin/osascript -e "display alert \"Manhunt could not start\" message \"The game files were not found in $ROOT.\"" >/dev/null 2>&1
    fi
    exit 1
fi
cd "$ROOT/recomp/game" || exit 1

# Controls: controls.txt in the project folder, made from the defaults once.
if [ ! -f "$ROOT/controls.txt" ] && [ -f "$ROOT/tools/controls_default.txt" ]; then
    cp "$ROOT/tools/controls_default.txt" "$ROOT/controls.txt"
fi
# Settings and keys added by later updates go to the end of controls.txt (with
# their default values); lines already there are left as they are.
if [ -f "$ROOT/controls.txt" ] && [ -f "$ROOT/tools/controls_default.txt" ]; then
    ADDED=""
    while IFS= read -r line; do
        key=$(printf '%s\n' "$line" | sed -n 's/^\([a-z_0-9]*\)[[:space:]]*=.*/\1/p')
        [ -n "$key" ] || continue
        grep -q "^[[:space:]]*$key[[:space:]]*=" "$ROOT/controls.txt" || ADDED="$ADDED$line
"
    done < "$ROOT/tools/controls_default.txt"
    if [ -n "$ADDED" ]; then
        printf '\n# Added by an update (%s):\n%s' "$(date +%Y-%m-%d)" "$ADDED" >> "$ROOT/controls.txt"
    fi
fi
export PS2X_KEYMAP="$ROOT/controls.txt"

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

# Session log (the five newest are kept).
LOGS="$ROOT/recomp/sessions"
mkdir -p "$LOGS"
ls -1t "$LOGS"/play_*.log 2>/dev/null | tail -n +5 | while read -r old; do
    case "$old" in "$LOGS"/play_*.log) rm -f "$old" ;; esac
done
LOG="$LOGS/play_$(date +%Y%m%d_%H%M%S).log"
BUILD="Build: $(cat "$ROOT/recomp/play/BUILD.txt" 2>/dev/null || echo unknown)"

if [ "$1" = "--terminal" ]; then
    echo "$BUILD"
    echo "Recording this session to $LOG"
    # script (part of macOS) records the output while the game still sees a terminal.
    exec /usr/bin/script -q "$LOG" "$RUNNER" "$ROOT/recomp/game/SLUS_208.27" "$ROOT/Manhunt.iso"
fi
echo "$BUILD" > "$LOG"
exec "$RUNNER" "$ROOT/recomp/game/SLUS_208.27" "$ROOT/Manhunt.iso" >> "$LOG" 2>&1
