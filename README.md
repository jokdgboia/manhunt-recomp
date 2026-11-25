# Manhunt (PS2, NTSC-U) → native Mac, via static recompilation

The PS2 game program is translated to C++ with [PS2Recomp](https://github.com/ran-j/ps2recomp)
and built as a native Apple Silicon app. This repository is the record of how:
the tools, notes, measurements and engine changes. Not the game itself.

- **How it was done, and what to reuse for the next game:** [RECOMP_LEARNINGS.md](RECOMP_LEARNINGS.md)
- **Play:** double-click `play_manhunt.command` (keyboard: WASD move, IJKL camera,
  arrows D-pad, X/Space ✕, C/Esc ○, Z □, V △, Q/E L1/R1, Shift L2/R2, Enter Start).
  Each session's output is saved in `recomp/sessions/` (five newest kept); a freeze
  leaves `[stall]` lines there.
- **Save snapshots:** `tools/card.sh save NAME` / `load NAME` / `list` keeps copies of
  the memory card (the game saves at the end of each scene), so you can go back to a
  scene with Load Game. `tools/card.sh test NAME` gives test runs that card.

## Layout

| Path | What |
|---|---|
| `tools/` | Scripts: disc reading (`iso9660.py`), Ghidra map merge, test runs (`run_boot.py`, with their own memory card in `recomp/testcard`), VU1 translator (`vu1_aot.py`), dashboard data (`recomp_stats.py`), disassembly helpers, `update_play_copy.sh`, `card.sh` |
| `patches/ps2recomp-manhunt.patch` | All engine changes against upstream PS2Recomp `e563698` (same as branch `manhunt-recomp` in `PS2Recomp/`) |
| `recomp/ghidra/*.toml` | Recompiler configuration (function map, library stand-ins) |
| `recomp/dashboard/` | Data behind the progress dashboard; `notes.json` is the hand-kept task list and change log |
| `recomp/profiles/` | macOS `sample` profiles of gameplay at each speed step (gzip) |

## Not in git

The disc image, the files extracted from it, everything generated from the game
(translated C++, captured VU1 microcode and its translation), downloaded tools
(Ghidra, JDK), the PS2Recomp checkout itself (it has its own git history) and run logs.
All of it can be regenerated: the steps are in RECOMP_LEARNINGS.md, section 1.
