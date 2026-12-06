#!/bin/zsh
# One scripted test run with presses and screenshots, summarised.
# Usage: tools/route.sh NAME SECONDS PRESSES SHOT_VSYNCS [ENV=VALUE ...]
#   PRESSES: PS2X_AUTOPRESS, e.g. 'v880:X,v1200:X,v2600:LU:240' (vN = at
#            vsync N, else seconds; button; hold in vsyncs or seconds)
#   SHOT_VSYNCS: e.g. 1300,2000 (99999: none); PS2X_SHOT_WINDOW=1 also saves
#            the window (the sharp picture; each capture stalls the window
#            ~0.3-0.5 s, so leave it out when measuring smoothness)
# Output in recomp/runs/NAME/ (boot.log and the shots). Never with the
# player's card: pass PS2X_MC_ROOT=<a copy> or run_boot.py's test card is used.
# Refuses to run while the player is playing (two copies share the CPU).
ROOT=${0:A:h:h}
cd "$ROOT" || exit 1
name=$1; secs=$2; presses=$3; shots=$4; shift 4
if pgrep -f 'recomp/play/ps2EntryRunner' >/dev/null; then echo "the player is playing; not running"; exit 1; fi
D="$ROOT/recomp/runs/$name"; mkdir -p "$D"
find "$D" -maxdepth 1 -name '*.png' -delete
find recomp/game -maxdepth 1 -name '*.png' -delete
for attempt in 1 2 3; do
  /usr/bin/caffeinate -u -t 3
  env "$@" PS2X_SHOTS=1 PS2X_SHOT_EVERY=999999 PS2X_SHOT_VSYNC=$shots PS2X_AUTOPRESS="$presses" python3 tools/run_boot.py $secs "$D/boot.log" > /dev/null 2>&1
  [ "$(grep -c '^\[perf\]' "$D/boot.log")" -gt 5 ] && break
  echo "attempt $attempt: no window, retrying"
done
find recomp/game -maxdepth 1 -name '*.png' -exec mv {} "$D/" \;
L="$D/boot.log"
perf() { grep -a '^\[perf\]' "$L"; }
echo "$name: frozen=$(perf | awk '{split($2,a,"=")} a[2]+0>30 && $4=="gameframes=0"' | wc -l | tr -d ' ')" \
  "minspeed=$(perf | awk '{split($2,a,"="); split($3,b,"="); if (a[2]+0>20) print b[2]+0}' | sort -n | head -1)" \
  "minshown=$(perf | awk '{split($2,a,"="); for(i=1;i<=NF;i++) if ($i ~ /^shown=/) {split($i,s,"="); if (a[2]+0>30) print s[2]+0}}' | sort -n | head -1)" \
  "slowpasses=$(grep -a -c '^\[slowloop\]' "$L")" \
  "gaps=$(perf | awk '{for(i=1;i<=NF;i++) if ($i ~ /^gaps=/) {split($i,g,"="); s+=g[2]}} END {print s+0}')" \
  "freezes=$(grep -a -c '^\[freeze\] no game' "$L") shots=$(find "$D" -maxdepth 1 -name '*.png' | wc -l | tr -d ' ')"
