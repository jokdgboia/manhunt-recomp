#!/bin/sh
# Memory card snapshots: keep copies of the game's saves and bring them back.
#
#   tools/card.sh list               saved snapshots
#   tools/card.sh save NAME          copy the player's card (recomp/game/mc0, mc1) to recomp/cards/NAME
#   tools/card.sh load NAME          make snapshot NAME the player's card (the current one is kept
#                                    as recomp/cards/before-load-<time> first)
#   tools/card.sh test NAME          make snapshot NAME the card test runs use (recomp/testcard)
#
# The game itself saves at the end of each scene, so a snapshot taken after a
# save lets you (or a test run) continue from that scene with "Load Game"
# instead of playing from the start. Run it while the game is closed.
set -e
ROOT=$(cd "$(dirname "$0")/.." && pwd)
CARDS="$ROOT/recomp/cards"
GAME="$ROOT/recomp/game"

copy_card() { # from-dir to-dir
    rm -rf "$2.tmp"
    mkdir -p "$2.tmp"
    for slot in mc0 mc1; do
        if [ -d "$1/$slot" ]; then cp -Rp "$1/$slot" "$2.tmp/$slot"; else mkdir -p "$2.tmp/$slot"; fi
    done
    rm -rf "$2"
    mv "$2.tmp" "$2"
}

case "$1" in
list)
    ls -1t "$CARDS" 2>/dev/null || echo "(no snapshots yet)"
    ;;
save)
    [ -n "$2" ] || { echo "usage: $0 save NAME" >&2; exit 1; }
    mkdir -p "$CARDS"
    copy_card "$GAME" "$CARDS/$2"
    echo "saved the player's card as $CARDS/$2"
    ;;
load)
    [ -d "$CARDS/$2" ] || { echo "no snapshot named '$2' (see: $0 list)" >&2; exit 1; }
    if pgrep -f "recomp/play/ps2EntryRunner" >/dev/null 2>&1; then
        echo "close the game first" >&2
        exit 1
    fi
    copy_card "$GAME" "$CARDS/before-load-$(date +%Y%m%d_%H%M%S)"
    for slot in mc0 mc1; do
        rm -rf "$GAME/$slot"
        cp -Rp "$CARDS/$2/$slot" "$GAME/$slot"
    done
    echo "the player's card is now snapshot '$2'"
    ;;
test)
    [ -d "$CARDS/$2" ] || { echo "no snapshot named '$2' (see: $0 list)" >&2; exit 1; }
    copy_card "$CARDS/$2" "$ROOT/recomp/testcard"
    echo "test runs now use snapshot '$2'"
    ;;
*)
    sed -n '2,13p' "$0"
    exit 1
    ;;
esac
