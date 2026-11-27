#!/bin/sh
# Double-click to play the recompiled Manhunt (opens in Terminal, then the game window).
#
# Keyboard (change it in controls.txt): WASD move (left stick), IJKL camera
# (right stick), arrow keys D-pad, X or Space = Cross, C or Esc = Circle,
# Z = Square, V = Triangle, Q = L1, E = R1, Left Shift = L2, Right Shift = R2,
# Enter = Start, Tab = Select. Cmd+F or F11: fullscreen. A connected game
# controller works too. Manhunt.app (tools/make_app.sh) starts it without Terminal.
# G changes the picture: soft (like a TV, the default), smooth (strongest edge
# smoothing), sharp. PS2X_SMOOTH=0/1/2 picks the starting one.
# The game is drawn at 4x the PS2's resolution on the GPU ("resolution" in
# controls.txt, 1 = off); H switches to the PS2's own picture and back.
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
# Card backup, controls (controls.txt), session log: see tools/launch.sh.
exec "$ROOT/tools/launch.sh" --terminal
