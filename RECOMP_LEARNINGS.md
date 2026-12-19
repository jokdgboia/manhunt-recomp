# PS2 static recompilation: reusable learnings

Notes from recompiling **Manhunt (NTSC-U, SLUS-20827)** with
[PS2Recomp](https://github.com/ran-j/ps2recomp) to run natively on an Apple
Silicon Mac (M4, macOS). Written so the next game goes faster. Start with
"Quick start for a new game", then use "Symptom → cause" while debugging.
The file is updated as the work goes on; the newest learnings are at the end of
each section.

---

## 1. Quick start for a new game

1. **Reuse the patched engine, not a fresh clone.** The local `PS2Recomp/` tree
   has many fixes to the translator and runtime (section 3). Either copy the
   whole tree or export the patches:
   ```sh
   cd PS2Recomp
   git diff e563698 -- . ':(exclude)ps2xRuntime/src/runner' \
       ':(exclude)ps2xRuntime/include/ps2_recompiled_functions.h' \
       ':(exclude)ps2xRuntime/include/ps2_recompiled_stubs.h' > engine.patch
   git ls-files --others --exclude-standard | grep -v src/runner   # new engine files (copy them too)
   ```
   Then drop the game-specific parts (`src/runner/manhunt_overrides.cpp`, `lgaud.cpp` if
   the new game doesn't use a USB headset).
2. **Get the ELF off the disc.** `tools/iso9660.py IMAGE cat /SYSTEM.CNF` names the boot ELF;
   `tools/iso9660.py IMAGE extract /SLUS_xxx.xx OUTDIR`. Extract the whole disc into
   `recomp/game/` too (the runner reads files relative to its working directory).
3. **Function map with Ghidra (headless).** Ghidra 12.2 + a JDK (Temurin 25), from the
   official sites. Run `analyzeHeadless` with PS2Recomp's
   `ps2xRecomp/tools/ghidra/ExportPS2Functions.java` → functions CSV + TOML.
   Ghidra's function boundaries beat the built-in analyzer, but it names few library
   functions: merge in the analyzer's SDK matches (`tools/merge_stubs.py` does this,
   and caps overrunning function ends / adds code Ghidra left undecoded).
4. **Translate:** `ps2xRecomp/.../ps2_recomp CONFIG.toml > recomp.log`, then
   `sh tools/sync_runner.sh` (copies only changed files with `rsync --checksum`, so
   the build doesn't recompile all ~2,400 unity batches).
5. **Build:** `cmake --build out/build --target ps2EntryRunner -j8` (Release, ThinLTO,
   unity batches of 32). A **full rebuild takes ~7 min** and happens whenever a header
   included by generated code changes: `ps2_runtime.h`, `ps2_runtime_macros.h`,
   `runtime/ps2_vu1.h` (included by `ps2_runtime.h`). Batch header edits; prefer opaque
   pointers / `.cpp`-local state so later iterations only rebuild one file.
6. **Run:** `python3 tools/run_boot.py SECONDS LOG [--skip-movies]` (see section 5).

Policy that worked well with this user: **never install anything without asking**
(and only official builds: Homebrew for ffmpeg, vendor downloads for Ghidra/JDK).
Game runs need the sandbox disabled (window, GPU, audio).

---

## 2. Pipeline facts worth knowing

- The translator emits one C++ function per guest function; **tail calls (`j func`)
  become direct C++ calls**, so a hook on the callee's entry wrapper won't see them.
  Hook the callers' helpers or patch at the call site instead.
- Game-specific fixes belong in an override file registered with
  `PS2_REGISTER_GAME_OVERRIDE("Name", "SLUS_xxx.xx", 0, 0, &apply)` in
  `ps2xRuntime/src/runner/` (runner sources are globbed, so a new file links automatically).
  Functions declared there that other TUs use must be at **global scope**, not in an
  anonymous namespace (link error otherwise).
- `sync_runner.sh` never deletes files, so hand-written files in `src/runner/` survive.
- The runner target is a unity build with a precompiled header: generated
  helper code placed in `src/runner/` must use unique symbol names.

---

## 3. Engine bugs found (generic: check/port these for every game)

### Translator (EE R5900 → C++)
| Instruction(s) | Bug | Fix |
|---|---|---|
| `SQRT.S` | EE reads the operand from **ft**, not fs (unlike MIPS docs) | `FPU_SQRT_S(ctx->f[ft])` — wrong value → NaN camera matrix → black 3D |
| `CVT.W.S` | must **truncate and saturate** (EE FPU has no Inf/NaN) | `ps2_cvt_w_s()` |
| MMI permutes `PEXEW PEXCW PROT3W PEXEH PEXCH PREVH PCPYUD PINTH PINTEH` | wrong lane shuffles | rewritten from the EE manual / PCSX2 |
| `PSLLVW PSRLVW PSRAVW` | wrong | `ps2_pshiftvw` |
| `PABSW PABSH` | must saturate (0x80000000 → 0x7FFFFFFF) | `ps2_pabsw/h` |
| `PADDUH PSUBUH` | unsigned saturation | `_mm_adds_epu16/_mm_subs_epu16` |
| `PMFHL PMTHL PMULTW/H PDIVW PDIVBW PMADD*` | HI/LO lane handling | context helpers in `ps2_runtime_macros.h` |
| VU0 macro `VDIV VSQRT VRSQRT` | x/0 → 0 (should be ±max), sqrt uses max(0,x) (should be \|x\|), RSQRT ignores fs | **not fixed yet** (Manhunt doesn't use them) |

Symptom of MMI bugs: "garbage/exploded 3D geometry" while menus and 2D are fine
(RenderWare packs vertex data with MMI).

### Runtime
- **GIF PATH3 masking:** after `MSKPATH3` unmask, release **exactly one GIF packet**
  (up to EOP), not everything held. RenderWare puts all of a frame's texture uploads in
  one GIF DMA chain with an unmask/mask pair per texture. Releasing all at once uploads
  textures before the models that use them → "rainbow noise" textures.
- **GS on its own thread** (async worker, sync before every privileged GS register access
  and before GS-reading kernel stubs) was a large speed win, and it was not the cause
  of the rendering bugs it was briefly suspected of.
- **Texture sampling:** read texels straight from VRAM; the old per-page snapshot copied
  8 KB per page miss and dominated the CPU renderer.
- **Rasterizer:** large primitives drawn in parallel 16-row bands (bands never share a
  VRAM word); 4-bit targets drawn serially.
- **EE performance counter (COP0 r25):** games use `MFPC` for timing (Manhunt's ms clock
  divides it by 294912). Make `cop0_perf` count EE cycles.
- **Script interpreters that time-slice on the performance counter** see our EE clock,
  which straight-line code does not advance: each script runs whole blocks in one slice
  where the PS2 spread them over frames, so script steps and the game's own updates
  happen in a different order. Manhunt gives each level script 0.1 ms of `MFPC` a frame
  (section 8); its cranes depended on that order (fixed in the game logic, not by
  charging the interpreter: a charge per instruction moved the order but did not restore
  it, and would change every script's pace on guessed costs). Suspect it when one
  scripted contraption misbehaves while the rest of the game is fine.
- **Memory card dates:** `sceMcSetFileInfo(port, slot, name, info, flags)` must keep what
  the game sets (flag 1 creation date, 2 modification date; `info` a `sceMcTblGetDir`).
  Manhunt overwrites a save in place, then stamps its *creation* date with the clock and
  shows that date in its save list: a no-op stub left every slot showing the day it was
  first used. Host creation dates do not survive copies (cp, Finder, backups), so the
  runtime keeps game-set dates in a hidden file per card directory (`.ps2x_mc_dates`,
  `name<TAB>YYYY-MM-DD HH:MM:SS`); a file without one reports its modification date.
- **`sceCdReadClock` keeps Japan time (UTC+9)**, as the console's clock does whatever the
  country; games convert it with libscf (`sceScfGetLocalTimefromRTC`: + timezone + summer
  time - 9 h, from `GetOsdConfigParam`, which reports the host's UTC offset). Local time
  there shifted every converted time by (offset - 9 h).
- **Spinning threads:** a thread that yields in a loop (e.g. `RotateThreadReadyQueue`
  until vblank) must be charged EE time, else the PS2 clock runs ~12× slow.
- **IOP batching:** stepping the IOP on every EE checkpoint (~32 cycles) cost 25% of the
  game thread; step it in ~4096-cycle batches (RPC/yields still catch it up).
- **SIF RPC:** run IOP handlers on the server's own thread (they may block on CD reads,
  vblanks or the EE); the EE caller blocks until completion. Bind-retry loops need a
  ~1 ms wait per attempt.
- **CDVD:** answer `sceCdSearchFile` from the image's own ISO9660 directory so EE and IOP
  agree on sector numbers. CD DMA writes whole sectors (Manhunt's sound driver reads past
  its module end on purpose).
- **libmpeg movies:** Sony's libmpeg calls the game's "no data" callback from inside
  `sceMpegGetPicture`; games that only feed the bitstream from there hang unless the
  stub makes that call. Treat the PSS program end code as EOF.
- **USB headset (lgaud.irx):** the real module unloads (no USB controller) and the game
  retries `sceSifBindRpc` forever. A stand-in server that reports "driver 1.9.2, no
  devices" fixes it.
- **Heap:** `SetupHeap(-1)` means "up to the main thread's stack".
- **DMA source chains have no tag limit on hardware.** Upstream's chain walker stopped
  at 4,096 tags; Manhunt sends a whole frame as one VIF1 chain (about 8,000 tags,
  3.6 MB, in heavy scenes), so the rest of the frame was dropped silently. Symptoms:
  in-engine cutscenes black; VU1 batches after the cut run with the *wrong microcode*
  (RenderWare skips an upload when its "resident code" tracker says it is already there)
  and loop until the cycle budget → multi-second freezes. Now capped at 1M tags / 64 MB
  only against broken chains; `PS2X_DMASTATS=1` prints each new largest chain.
- **Memory card directories list in creation order on hardware.** `sceMcGetDir` returns
  `.`, `..`, then the entries in the order they were created, and games index into that
  table: Manhunt reads its 8 save slots from entries 5–12 (after `icon.sys`, the icon and
  its data file) and never looks at 0–4. Upstream sorted names alphabetically, which put
  `MANHUNT0.SAV` at entry 4, so every slot showed EMPTY and saves could not be loaded
  (the game still wrote them). Host creation times are not enough either: copying a
  card folder rewrites them (`cp -R`: copy order, so saves can land before `icon.sys`
  and show EMPTY again; `cp -p`/Finder-like copies: modification times). So each card
  directory keeps its own order in a hidden `.ps2x_mc_order` (one name per line, an
  empty line for a free entry, as on the card: a new file takes the first free entry,
  a rename keeps its place); copies carry it along, and directories without one start
  from the creation times. Skip host dot-files such as `.DS_Store` (they would shift the
  indices, and a directory holding only them counts as empty for deletes). The `[MC]`
  log prints opened paths and the listing order.
- **The IOP clock must not run ahead of the EE clock.** RPC bursts (the synchronous-RPC
  wait, up to 10 ms of IOP time, and a 0.5 ms catch-up after each call) advanced IOP time
  without advancing EE time, and every EE step then ran the IOP by its full share again.
  With many sound and disc requests in gameplay, IOP time drifted ~10% ahead of real
  time: the SPU2 made ~53,000 samples per real second for a 48 kHz output, the surplus
  was thrown away (garbled sound), and IOP timers ran fast too. Now an EE step only
  brings the IOP up to the EE clock (EE cycles / 8); bursts run ahead and are paid back;
  leads over 50 ms (boot-time module loads) are forgiven. `[perf] iopahead=` shows it.
- **GS pixel and texel rules.** The GS samples a pixel at its integer corner (top-left
  fill rule), and addresses texels half a texel back, (u - 0.5), for nearest as well
  as bilinear (nearest = floor(u - 0.5)). Upstream sampled pixel centres and used
  floor(u) for nearest. Most drawing looks the same either way; render-to-texture
  chains do not. Manhunt hides a light's glow behind walls by drawing a 16x16 box with
  the depth test into the frame's alpha, averaging it 16->8->4->2->1 with bilinear reads
  at exact texel corners, and reading the result with a nearest lookup at
  (x + 1.0, y + 1.0). Only the GS rules line those up; with centre sampling every step
  read the world next to the box (alpha 0x80), so glows flooded the screen through
  buildings at ~18x. The game's own texture coordinates told the rules apart. Coverage
  on integer points needs an exact top-left rule (edge functions in double are exact for
  12.4 coordinates), or quads sharing a diagonal draw it twice. `PS2X_GS_PIXEL=center`.
- **Deinterlacing for a progressive monitor.** Upstream presented interlaced output
  "bob" style: each vsync only the current field's lines, doubled. Shown every vsync,
  the whole picture moves a line up and down 60 times a second (a player called it
  vibrating) and text loses half its vertical detail. Games that draw whole frames
  (Manhunt: 448 lines, each frame held for two fields) should be shown as they are.
  `PS2X_DEINTERLACE=bob` keeps the old way for games that draw single fields.
- **VU1 interpreter:** the cycle-accurate model is right but slow. "Fast mode" (commit
  VF/VI/ACC results at once) is exact, because the VU stalls on every read of a pending
  result. Flags, Q, P, stores and XGKICK keep their delayed pipelines.
- **VIF1/VU1 on a worker thread.** On the PS2 the CPU starts a frame's VIF1 DMA and goes
  on while VU1 transforms it. Running that work inside the DMA start made Manhunt's heavy
  cutscenes run at ~73%. One ordered queue for VIF1 and GIF (PATH3) transfers on a worker
  (copies of the data taken at the start, so the game may reuse its buffers) keeps the
  GS input in exactly the old order; the game thread keeps the I/O registers and applies
  the completions (D_STAT, CHCR.STR, DMAC handlers through a scheduler event). Wait for
  the worker before VIF1/GIF register access and VU1 memory access. `PS2X_VU1_ASYNC=0`
  runs it in line. Result: 100% speed in the heavy stretch, but there the game draws only
  17-22 frames/s, because it waits (in whole vblanks) for the previous frame's list,
  and the worker needs ~29 ms of VU1 work per frame: VU1 speed is now the limit.
- **Host overrides must return like `jr ra` (set `ctx->pc = ra`).** `dispatchGuestBranch`
  takes "pc unchanged" as a normal return, but when a scheduler checkpoint falls on the
  call, the call is deferred and the *dispatcher* runs the override, then simply runs pc
  again: an override that leaves pc at its own address is called forever. Manhunt froze
  that way in its texture-cache lock override (no flips, CPU pacing on vblanks, pc
  0x117ad0 every time), once the DMA worker's completion events made checkpoints at
  that call likely (1 run in 2-6). Generated stub wrappers already set pc = ra first.
  Diagnose with the `[freeze]` report (below): the current thread's pc never moves.
- **EE variadic arguments are 64-bit slots.** The EE's gcc gives every variadic argument
  an 8-byte slot: a variadic function saves a2..t3 with `sd` at 8-byte steps and its
  va_list points at the first unnamed slot (32-bit values in the slot's low word); a
  double (soft-float) or long long fills one 64-bit register. HLE `vsprintf` stepping 4
  bytes read the high half of the first slot (0) as the second argument (Manhunt's
  scene-complete screen: "Style Points [(null)]"); register `sprintf` reading O32-style
  register pairs garbled `%f`. Check any HLE that walks a guest va_list.
- **"pc unchanged" must not count as a return while the callee is being suspended.**
  The same rule misfired with *recursion*: Manhunt's RenderWare packet builders A
  (0x432ae8) and B (0x4324e8) call each other (X → A → B → A …). When the scheduler
  deferred the inner call B → A, pc was left at A's entry; unwinding, the outer call
  X → A saw pc == its target, took it for "returned", and X ran on with the inner
  frame's registers (sp 0x30 off), returned through a wrong stack slot into the frame
  presenter 0x43ed18 with ra = 0x43ed18, which then called itself forever: the same
  frame shown at 30 fps, sound on, input dead, no `[freeze]` (flips continue). ~1 run
  in 2 once the DMA worker made checkpoints frequent. Fix: count every unwind start
  (a checkpoint that fires, a jump out of the function, a missing target) and accept
  "pc unchanged" only if nothing below the call started unwinding
  (`g_eeGuestUnwinds` in `dispatchGuestBranch`). Any game with recursion between
  functions can hit this; found with `PS2X_XFER_TRIGGER` (section 5).
- **Interrupts wait while the thread has them off (DI).** Translated DI/EI only flip
  Status.EIE; the scheduler delivered queued handlers, processed events and preempted
  threads at any checkpoint regardless. On the PS2 all of those are interrupts, and
  games rely on it (Manhunt swaps the DMA lists its DMA-end handler chains with
  interrupts off), which matters once completions arrive from another thread. Now a
  thread with EIE clear sees nothing asynchronous until its EI (`PS2X_DI_HOLDS_IRQ=0`:
  old way). Measure the safety valve in host time (1.5 s here): Manhunt polls GIF_STAT
  with interrupts off while the worker catches up, and its polling races the EE clock,
  so a valve in EE cycles fired in normal play and let events in mid-swap.
- **A freeze report beats guessing.** The stall watchdog watched vsyncs, which go on
  during such a freeze. Now the window thread asks the game thread, after 4 s without a
  game frame, to print its own view (`[freeze]` lines): threads with pc/ra/EIE, pending
  invocations, DMA worker counters, DMA/GIF registers, and the game's own counters.
- **libmpeg stream callbacks.** Types: M2V 0, IPU 1, **PCM 2**, ADPCM 3, DATA 4. libmpeg
  calls the handler *inside* sceMpegDemuxPss(Ring) and a return of 0 means "my buffer is
  full, give me this packet again": demuxing stops there. A stand-in that queues the
  handler for later and ignores its result loses every refused packet (all of them
  while the player's sound is starting up). Keep sound packets in a queue, copied at
  demux time (the read ring is refilled by then), offer them one at a time, drop one
  only when taken, and hold the demux while too much sound waits. The copy's address
  matters: Manhunt's handler wraps a pointer at or past its read ring's end.
- **PSS movie sound** (`SShd`/`SSbd` in private stream 1, each payload led by
  `ff a0 00 00`): codec 1 = 16-bit little-endian PCM, 48 kHz, stereo, interleave 0x200.
  Played by SPU2 AutoDMA (`sceSdBlockTrans`): blocks of 512 bytes of left samples then
  512 of right, looping over an IOP buffer the game refills half by half while polling
  `sceSdBlockTransStatus`. Report the position the sound has really reached (samples
  produced), not a counter moved per poll.
- **IOP heap allocators must reuse freed blocks** (first fit from the bottom, like the
  IOP's sysmem). One that searched up from the highest block ever handed out ran out
  after a few movies and loads; the 24 KB movie sound buffer then came back as 0 and
  the game streamed its sound to IOP address 0. Here modules get the bottom of IOP RAM
  and the heap the top; a full heap now spills into the free RAM between them.
- **Sound must keep the EE's pace, not the IOP's.** The IOP runs ahead of the EE clock in
  RPC bursts (loads); an SPU2 clocked by IOP time makes a burst's worth of sound at once
  and the host, playing in real time, drops it (the menu music skipped ~1.3 s at the
  new-game load). Clock the SPU2 by the EE clock (never ahead of it), and keep servicing
  it while the IOP waits for the EE to catch up (`PS2X_SOUND_FOLLOWS_IOP=1`: old way).

---

## 4. Symptom → likely cause

| Symptom | Where to look first |
|---|---|
| Pink/black screen at boot | GS init / display registers (PMODE, DISPFB, DISPLAY) in the run:tick log line |
| Hang on a loading screen with no errors | an IOP RPC that never returns (USB/headset, sound, streaming), `sceSifBindRpc` retry loops; trace with `PS2X_RPC_TRACE` |
| Movie never ends / hangs | libmpeg callback (section 3); `PS2X_SKIP_MOVIES=1` to get past them |
| Menus fine, 3D exploded | MMI translations |
| 3D black, HUD visible, no crash | NaN in matrices: a single FPU instruction (SQRT.S here). Peek the camera matrix with `PS2X_PEEK` |
| Rainbow / noise textures | PATH3 mask ordering (texture uploads vs geometry) |
| White sheet / missing textures | the game's texture cache or VRAM allocator starving (RenderWare raster locks) |
| A picture screen is one flat colour (every pixel the same) | a textured quad drawn untextured: the colour is its vertex tint. The texture is bigger than the texture cache, or not resident (section 8, bonus pictures) |
| Replacement textures turn sharp a moment after a level appears | pictures decoded or uploaded too late: count textures drawn without their picture; decode from the loading screen on, upload before the first draw (2026-12-15 paragraph in section 11c) |
| The window freezes ~0.2 s now and then, more after long movies | bulk GL texture deletions (~0.08 ms each) or `glGenerateMipmap` on big textures: time them in `[slowloop]` |
| Judder at a high scale although frames all arrive | the window repainting unchanged pictures on a 100-120 Hz display; repaint only when the shown picture changes |
| Game runs at a fraction of real time but GS thread idle | VU1 interpreter / EE scheduler; profile (section 6) |
| Clock-dependent logic too slow/fast | COP0 perf counter, spinning-thread time charging |
| Some scenes slow, game thread waiting in `gsAsyncSync`, GS worker ~100% busy | GS-bound: `PS2X_GSLOAD=1`, then parallelize (section 6) |
| Cutscene/effect black, or freezes of seconds with `[vu1budget]` hits (`PS2X_VU1STATS=1`) | DMA chain cut short (`[dma] chain cut` in the log; section 3), or the wrong VU1 program resident: log uploads/calls with `PS2X_VU1PROGLOG=start:secs` |
| Black band on one side of a *screenshot* only | the game displays 512 of the 640-wide buffer; the window stretches it, so check the window before chasing it |
| Light glows/halos through walls, far too bright | GS pixel/texel rules (section 3); find the passes with `PS2X_PROBE=-1,0,secs,n` plus `PS2X_PROBE_ADD=1` / `PS2X_PROBE_SELF=1` / `PS2X_PROBE_ALPHA=0x48` |
| Sound garbled or crackly although the game runs at ~100% | `[perf]`: `dropped>0` or `pitch` pinned at +5% means the SPU2 makes more than 48,000 samples/s (IOP clock ahead, section 3); `gaps` mean the game itself is slow there |
| Frame drops or stutter at 100% speed | `[perf]`: `shown` < `gameframes`, high `getframe`/`loopmax`: the window waits for the renderer; pick frames up on their own thread (section 6) |
| Saves exist on the card but the game's load menu shows the slots empty | `[MC] GetDir` order (`[MC]` lines list it): games expect creation order (section 3) |
| Save list shows old dates (the month a slot was first used) or times hours off | `sceMcSetFileInfo` ignored, or the CD clock not in Japan time (section 3); `[MC] SetFileInfo` lines show what the game set |
| One control does nothing in one place (a crane, a vehicle) while the game runs on | an input gate a cutscene start turned off and nothing turned back on: watch the gate with `PS2X_WRITEWATCH=addr,secs`, compare runs with `PS2X_WATCHV` (Manhunt: section 8, the cranes) |
| A scripted object behaves differently from the PS2 | script time slices on `MFPC` (section 3): log them (`PS2X_MANHUNT_SCRIPTLOG`), compare the order of script steps and game updates |
| Freeze (no game frames, CPU still waiting on vblanks), the same pc in every `[freeze]` report | a host override that returns without `ctx->pc = ra`, called again and again by the dispatcher (section 3); else an interrupt delivered under DI |
| Picture frozen but frames still flip, sound plays, input dead (`PS2X_PAD_TRACE=1` prints `[pad] no pad read`) | a function returning into its own start after a call took a suspension for a return (section 3, recursion); `PS2X_XFER_TRIGGER=<that function>` prints the 400 transfers before it |
| Movie sound is loud noise | samples a byte out of step: lost or misordered sound packets (libmpeg callback semantics, section 3). Check level and smoothness (RMS, lag-1 correlation: speech ~0.7, music ~0.99, misaligned PCM ~0.1 with RMS ~18000) and compare an IOP buffer dump (`PS2X_PCM_DUMP`) with the stream in the disc image |
| Movie silent, `[iop:heap] no room` | the IOP heap allocator (section 3) |
| A sound that worked once is silent the next time (or comes after a 1-2 s freeze) | a preloaded stream died while the game still counts it loaded: compare the game's slot bookkeeping with the stream status bytes (`PS2X_WATCHV`, MultiStream status via `PS2X_RPC_TRACE`); Manhunt: section 8, execution sound |
| Lamp glows or a lens flare appear over walls only after a 2D-draw change (widescreen, scaling) | the game measures lamp visibility from frame-buffer pixels (copies, halvings, a one-pixel read stretched over the glow): leave draws that read a frame buffer alone (section 8, lamp glows) |
| Picture freezes for good while sound and game go on (`[perf]` `gameframes` 60, `shown` 0-1, `loopmax` and `[slowloop]` passes growing to seconds) | the window's GPU redraw fell behind: each pass replays every frame recorded meanwhile, so a redraw slower than the game grows without bound, and anything in it that is not linear in the frames (widescreen grouping) makes it explode (section 11c, "window backlog") |
| Lamp glows (and their light beams) vanish after a small move in the scaled picture only; the PS2-sized picture keeps them | depth compared more finely than the GS does: the visibility square and the bulb are within one Z step (section 11c, "Depth in whole steps") |
| Lamp haze or glows flicker on and off while walking in the scaled picture, too bright when on; the PS2-sized picture holds them steady and softer | a region averaged by repeated bilinear halvings degenerates into point samples at a scale (section 11c, "Halvings only average on the PS2's grid") |
| A 2D element appears twice in widescreen (e.g. a tape's reels on a loading screen), one at each width | the screen draws its picture once and redraws only what moves; per-frame narrowing put the moving part elsewhere than in the first frame (section 11c, "Flat screens at 4:3") |
| Big translucent flat-coloured triangles (red here) in the corners of rooms in the scaled picture only; the PS2-sized picture is clean | a mipmapped texture in CLAMP mode whose coordinates run far outside the picture (projected decals): the smallest level averages the picture. Outside, sample the full-size level (section 11c, "Clamped textures") |
| The game itself slows (fewer `gameframes`, `[perf] hdwait` near the window) at higher scales in busy scenes, the GPU timer 75-80% busy | GPU waits in the window loop (texture updates, blits) and pixels shaded behind others: a shader that writes depth or may discard turns off hidden-surface removal (section 11c, "Drops at 5x") |
| Something "broke" after a change | A/B with every new switch off **at the same game time (vsync)**, not wall-clock |

---

## 5. Test harness and switches (all `PS2X_*` env vars)

- `tools/run_boot.py SECONDS LOG --skip-movies`: runs under a **pseudo-terminal** (C++
  streams are line-buffered only on a TTY, so the log survives a kill), wakes the display
  with `caffeinate -u` (with the display asleep macOS has no screen and the window
  can't open), caps the log at 200 MB.
- **Input scripting:** `PS2X_AUTOPRESS="15:X,18:X,215:LU:25"` = press X at 15 s, …, hold
  left-stick-up from 215 s for 25 s. Names: buttons, `L2/R2`, sticks `LU LD LL LR RU RD RL RR`.
  A leading `v` counts emulated vsyncs instead (duration too; default 12):
  `"v880:X,v4400:LU:300"`. Use vsyncs for routes: host seconds drift with load times and
  speed (a seconds route that walked at 75% speed did nothing at 100%), vsyncs replay
  the same game moment every run. Keyboard: WASD = left stick, arrows = D-pad,
  IJKL = right stick, X/Space = ✕, C/Esc = ○, Z = □, V = △, Q/E = L1/R1,
  Shift = L2/R2, Enter = Start, Tab = Select.
- **Screenshots:** `PS2X_SHOTS=1 PS2X_SHOT_EVERY=N` → `frame_N.png`;
  `PS2X_SHOT_VSYNC="4700,4900"` → `vsync_N.png` at exact game vsyncs (use for A/B).
  Tile them with `sips` + a small Python script for side-by-side review.
- **Control flow:** `PS2X_XFER_TRIGGER=addr` keeps the last 400 guest transfers (calls,
  jumps, scheduler dispatches and yields, interrupt start/end, with sp/ra/a0/v0) and
  prints them the first time a transfer reaches `addr` with ra == addr (a function about
  to return into its own start). `PS2X_PAD_TRACE=1`: pad state changes, a line every 300
  reads, and when reads stop for 3 s of game time a `[freeze]` thread report, a 3 s call
  profile and the transfer history; also the motor alignment (`[pad] act align`) and
  each change of the vibration motors (`[pad] motors small=.. large=..`).
  `PS2X_RUMBLE_TEST=1`: 0.6 s of each vibration motor once the controller is ready.
- **Window smoothness:** `[perf]` `shown` (new frames reaching the window per 2 s; 60 at
  30 frames/s) and `loopmax` (longest window pass) next to `gameframes`: when the game
  holds 60 but `shown` drops, the window side stalls. `[slowloop]` (always on, at most
  300 a session; threshold `PS2X_SLOWLOOP_MS`, default 50): for each slow pass the time
  in present (swap; ~16 ms of it is waiting for the display), frame upload, GPU redraw
  and rumble, and what the redraw did (primitives, new textures, mipmaps, pack
  pictures, frame uploads, region copies). Window shots (`PS2X_SHOT_WINDOW=1`) stall the
  window 0.3-0.5 s each: leave them out when measuring.
- **`tools/route.sh NAME SECONDS PRESSES SHOT_VSYNCS [ENV=..]`**: one scripted run into
  `recomp/runs/NAME/` with a summary (frozen windows, lowest speed, fewest frames shown,
  slow passes, sound gaps). The session scratchpad was cleared between sessions (scripts
  and save-state copies gone): keep reusable test scripts in `tools/`.
- **GPU redraw:** `PS2X_HIRES=N` (scale; 1 = off), `PS2X_HIRES_DUMP=seconds` (every scaled
  buffer and some decoded textures as PPM), `PS2X_HIRES_TRACE=n` (draws reading frame
  buffers), `PS2X_HIRES_SHOW=fbp` (present that buffer instead), `PS2X_GPU_ONLY=0` (the
  CPU keeps drawing frame buffers while the GPU picture is shown),
  `PS2X_GPUONLY_DEBUG=1` (pages, writers and the primitive at a GPU-only stop; `=2`
  logs would-be stops without stopping), `PS2X_TEXTURE_FILTER=0/1` (smooth textures),
  `PS2X_TEXTURE_STATS=1` (how textured draw runs were filtered, every 2 s),
  `PS2X_TEXTURE_DUMP=1` / `PS2X_TEXTURE_PACK=0/1` / `PS2X_TEXTURE_DIR` (texture packs),
  `PS2X_HIRES_STATS=1` (copies, copies skipped, widescreen grouping, redraw and GPU
  times every 2 s), `PS2X_HIRES_NATIVE_REDUCE=0` (shrinking frame-buffer reads sampled at
  the scaled grid, the old way), `PS2X_FLAT_SCREEN_FRAMES=N` (frames with a 2D layout and no 3D before a
  screen is shown at 4:3; default 4, 0 = never), `PS2X_CALLPROFILE` now also prints `[callprofile:pairs]`
  (every callee:caller:count), `PS2X_HIRES_TRACE_AT=seconds` (with `PS2X_HIRES_TRACE=n`:
  start then and list every primitive of short runs),
  `PS2X_HIRES_AHEAD=N` (frames the redraw may fall behind before the game waits;
  default 1, 0 = never wait), `PS2X_HIRES_ZQUANT=0` (exact float depth instead of whole
  Z steps), `PS2X_HIRES_COPY=blit` (region copies by blits), `PS2X_HIRES_TEST_DELAY_MS=N`
  (tests: N ms more redraw per frame), `PS2X_HIRES_PASS_TRACE=seconds` (the draw targets
  of one redraw pass in order, with runs and primitives; `PS2X_HIRES_STATS` also counts
  target switches). At start the log says how 16-bit Z is done (`[hires] 16-bit Z in whole
  steps: ...`). Window shots (`PS2X_SHOT_WINDOW=1`) are read at
  once and encoded on a thread (encoding stalled the window 0.3-0.5 s, and the game
  now waits for the window).
- **Frame composition:** `PS2X_FRAMEDUMP=seconds` lists every draw of ~3 frames from then
  on (runs of equal state on one line: target buffers, texture source, blend, tests).
- **Frame timeline:** `PS2X_FRAMELOG=start:secs` writes `framelog.txt` (in the game
  folder) with host-time events: transfers handed to the DMA worker (K), worker jobs
  (S/E, with their duration), completions applied (A), the game thread waiting for the
  worker (W), vblanks with a flag for a new frame (V) and vblank pacing waits (P). Group
  it per game frame to see whether VU1 work, GS drawing or a wait sets the frame time.
- **Comparing two runs** (found where the intro bug lives, see section 14):
  `PS2X_PAGEHASH="v1,v2"` prints a hash of every 4 KB page of EE RAM, the scratchpad and
  the IOP's 2 MB at those vsyncs (diff two bad runs for noise, then against a good one);
  `PS2X_PEEKV="vsync:addr,…"` (0x70000000+ = scratchpad), `PS2X_IOPDUMP="vsync:page,…"`;
  `PS2X_THREADS_AT="v1,v2"` (threads, semaphores, event flags); `PS2X_FILL_AT=
  "vsync:lo-hi:byte"` (experiment: overwrite an EE range); `PS2X_SIF_WATCH=lo-hi`
  (IOP->EE copies with checksums); `PS2X_CDREAD_TRACE_FROM=secs` (every IOP disc read);
  `PS2X_RPC_TRACE_FROM=vsync`, `PS2X_RPC_TRACE_WORDS=16`; `PS2X_FIO_TRACE_FROM=vsync`;
  `PS2X_SD_TRACE_FROM=vsync` (libsd remote calls); `PS2X_PCM_OFF=1` (movie sound back to
  a simulated position, for A/B).
- **Memory:** `PS2X_PEEK="secs:addr,…"`, `PS2X_FINDWORD="secs:word,…"`,
  `PS2X_WRITEWATCH=addr,secs` (reports the guest PC of writes, the first 80 after
  `secs`: start it just before the moment, a value written every frame uses them up),
  `PS2X_WATCHV="vsync:count:addr,…"` (those words on one line every vsync: run a good
  and a bad case and compare frame by frame), `PS2X_POKEV="vsync:addr=value,…;vsync:…"`
  (write words at those vsyncs, hex; e.g. try camera offsets live), `PS2X_RAMDUMP`.
- **VIF1 frames ahead:** `PS2X_VIF1_AHEAD=1` lets only the running big VIF1 transfer
  complete at PS2 time (default 2: also the one queued behind it; section 6).
- **Widescreen trace:** `PS2X_WIDE_TRACE="secs,secs,…"` (at each time, every flat draw of
  the next 3 redraw batches: buffer, state, texture, box, the group it joined).
- **Widescreen:** on by default in Manhunt (the game's RATIO option);
  `PS2X_MANHUNT_WIDESCREEN=0` leaves the option and camera to the game (4:3 unless
  chosen). The regression references are 4:3: compare pictures with
  `PS2X_MANHUNT_WIDESCREEN=0`.
- **Debug panel** (ImGui "Runtime Debugger"): hidden by default since 2026-12-06 (its
  collapsed title bar sat over the picture's corner, more visible in a 16:9 window);
  F1 shows it.
- **Manhunt scripts:** `PS2X_MANHUNT_SCRIPTLOG=secs` (from then on the first 400 time
  slices of the level scripts: owner, instructions run, end state, counter used, where
  it stopped). A save state holds IOP RAM too: section `IOPE` begins with `IMEM` (tag,
  u64 size, u64 byte count, then the 2 MB), so module variables can be read offline.
- **Sound level:** every `[perf]` line ends with `level` (loudest output sample in the
  window, dB) and `quiet` (longest stretch below -50 dB, ms): the game's own sound gone
  quiet, where `silent` counts the queue running dry. Measured in muted runs too.
- **Unit tests:** `ps2xTest` does not build in this fork (`ps2_gs_tests.cpp`); to test a
  stub, link a one-off program against `libps2_runtime.a` with the runner's compile
  flags (`compile_commands.json`) and link line (`ps2EntryRunner.dir/link.txt`) plus a
  stub function table (see `ps2xTest/src/test_function_table.cpp`).
  Recipe that found the "wrong microcode" bug: FINDWORD the address of a code packet →
  a global holding it → WRITEWATCH that global → the function that decides uploads.
- **GS:** `PS2X_PROBE=x,y,secs[,n]` (which primitives cover a pixel, their state, and
  the pixel after each), `PS2X_HIRES_PROBE=x,y,secs[,n]` (the GPU side: the draw runs
  over that pixel, their texture, the scaled pixel before and after; `PS2X_HIRES_PROBE_TYPE=3`
  keeps one primitive type; each texture saved once as `hprobe_tex_<hash>_<w>x<h>.rgba`).
  Scaled-picture glitch: is it the game or the redraw? Compare `vsync_N.png` (CPU, with
  `PS2X_GPU_ONLY=0`) with `window_N.png` (`PS2X_SHOT_WINDOW=1`) from the same run.
  Also `PS2X_TEXDUMP=psm,secs` (BMPs of textures as sampled), `PS2X_TBPTRACE`,
  `PS2X_UPLOADPROBE=lo,hi`, `PS2X_GIFSTATS`, `PS2X_PATH3TRACE`, `PS2X_GS_ASYNC=0`,
  `PS2X_ASPECT=raw` (no 4:3 correction).
- **VU1:** `PS2X_VU1STATS` (pairs/cycles/stall%/budget hits every 2 s), `PS2X_VU1OPSTATS`
  (opcode histogram), `PS2X_VU1TRACE=secs`, `PS2X_DUMPXGKICK=secs`, `PS2X_DUMPPRIM=hexprim`,
  `PS2X_MPGSTATS` (distinct microcode uploads), `PS2X_VU1_EXACT=1` (slow exact model),
  `PS2X_VU1PROGLOG=start:secs` (every MPG upload / MSCAL / DMA kick with the code word
  at the start address: shows which program a batch really ran), `PS2X_VIFHIST`,
  `PS2X_VU1TRACE_ITOP=n` (trace only programs started with that ITOP).
- **DMA:** `PS2X_DMASTATS=1` (largest source chain so far: tags, bytes),
  `PS2X_VU1_ASYNC=0` (VIF1/VU1 and GIF transfers in line instead of on the DMA worker),
  `PS2X_DI_HOLDS_IRQ=0` (deliver interrupts even while the thread has them off).
- **GS renderer:** `PS2X_GS_BATCH=0` (no batching), `PS2X_GS_BATCHCHECK=1` (byte-exact
  batch checker), `PS2X_GSLOAD=1` (time per primitive kind; turns batching off),
  `PS2X_GS_PIXEL=center` (old pixel-centre rules, for comparison),
  `PS2X_GS_ASYNC_DRAW=0` (draw each batch before taking the next packets),
  `PS2X_GS_DECODED=0` (sample textures from VRAM, not from the decoded copies),
  `PS2X_GS_TEXCHECK=1` (sample both ways and report differences).
- **Picture:** `PS2X_SMOOTH=0/1/2` (sharp, soft, smooth; G cycles while playing),
  `PS2X_DEINTERLACE=bob`, `PS2X_SHOT_WINDOW=1` (with `PS2X_SHOT_VSYNC`: also save the
  window as shown, after smoothing and scaling).
- **Window and sound:** `PS2X_PRESENTER=0` (pick frames up on the window thread),
  `PS2X_VSYNC=0` (free-running 60 Hz window loop). Every run and player session prints a
  `[perf]` line every 2 s: `speed`, `gameframes` (flips) vs `shown`, `vsyncs`/`skipped`
  (picked up), `getframe` (avg/max ms per pick-up), `drew` (pick-ups that had to draw
  queued primitives), sound `q`/`min` (queued ms), `gaps`, `silent`, `pitch` range,
  `dropped`, `spu2drop` (sound the SPU2 made ahead of the host and dropped), `iopahead`,
  and the game thread's `vif1`/`gswait`/`paced`/`idle`/`vu1wait` shares.
- **Save states:** `PS2X_SAVESTATE_DIR` (default `../savestates` from the game folder),
  `PS2X_SAVESTATE_AT="save:110,load:215"` (host seconds; for tests).
- **Sound:** `PS2X_MUTE=1` (silent; `run_boot.py` sets it unless `PS2X_MUTE=0`),
  `PS2X_PCM_DUMP=file` (the movie sound buffer once, mid-movie, to compare with the
  disc), `PS2X_SOUND_FOLLOWS_IOP=1` (old SPU2 pacing). `[spu2:pcm]` lines give a
  movie's sound level every 2 s (peak, rms, clipped, smooth).
- **IOP/EE:** `PS2X_RPC_TRACE=sid,…`, `PS2X_DEBUGPRINT=addr` (route the game's stripped
  debug print to the log), `PS2X_CALLPROFILE=start:secs` (functions called, and with it
  `[loopprofile]`: the loop heads passed most, sampled every 16th pass, with the cycles
  each pass is charged), `PS2X_LOOP_CYCLES=flat` (charge every loop pass 32 cycles, as
  before 2026-11-27).
- Disassembly helpers: `tools/eedis.py ADDR` (annotated, from the generated C++ comments),
  `tools/irxdis.py` (IOP modules).

---

## 6. Performance

- Profile with macOS `sample <pid> 10 -file out.txt` while the game is in the scene
  you care about (start it in the background, sample after N seconds). Compute
  **self time per function per thread**; inclusive counts double-count inlined frames.
- Manhunt gameplay (before the VU1 translator): game thread 100% busy — **VU1 interpreter
  ~67%**, EE scheduler ~10%, IOP ~4%, game code small; GS worker ~23% busy. Speed
  ~20–25 of 60 vsync/s. VU1 workload ≈ 1M instruction pairs per frame (60M/s at full
  speed); the interpreter ran ~46 ns/pair.
- Microcode is re-uploaded constantly (RenderWare swaps pipelines: hundreds of `MPG`
  uploads per second, ~15 distinct programs at 0x1000–0x3FFF), so anything keyed on
  "code generation" must re-identify code cheaply (hash the block, not 16 KB).
- **Once VU1 is fast, the software GS becomes the bottleneck in heavy scenes.** Signs:
  the game thread waits in `gsAsyncSync()` (here 29% of it, at every flip, from the
  vblank handler's CSR read) and the GS worker thread is ~98% busy. `PS2X_GSLOAD=1`
  splits renderer time by primitive kind: Manhunt's intro draws ~500,000 small
  textured triangles a second (~150 px each), all *serially*, because only primitives
  over 8,192 px were split into parallel row bands.
- **Fix: queue primitives and draw the queue band-parallel.** Each 16-row band draws
  every queued primitive in order, so per-pixel order is exactly serial order. Cut the
  queue when a new primitive's texture pages overlap queued writes (or its writes overlap
  queued texture reads), when two buffer layouts write the same pages, and before any
  other VRAM access; give indexed textures the CLUT that was current when they were
  queued. Track pages as a 512-bit mask (4 MB / 8 KB). Result: intro 64–81% → 100%.
- **Verify renderer changes byte-exactly in the real game:** `PS2X_GS_BATCHCHECK=1`
  draws each batch both ways from the same VRAM and compares all 4 MB. It caught a
  palette bug on the first try; the clue was that *serial* drawing was not repeatable
  either (the helper threads of large primitives did not inherit the CLUT snapshot).
- **Thread priorities matter on Apple silicon (4 performance cores).** GCD workers at
  user-interactive QoS preempted the default-QoS game thread, so parallel drawing made
  CPU-bound gameplay *slower* (104% → 88%). Run the emulated CPU and the GS worker at
  user-interactive (`pthread_set_qos_class_self_np`) and helpers at user-initiated.
- **Let the CPU's GS sync wait for packets, not for deferred drawing.** Tried: `sync()`
  queues a flush marker so a waiting CPU also waits for the queued triangles to be
  drawn (and presentation stops flushing from the UI thread). Measured worse (78–98%
  instead of 100% in the camcorder scene): the CPU loses its overlap with drawing.
  What needs drawn pixels flushes anyway (FINISH, VRAM read-back, transfers, the
  presentation snapshot), so the plain packet-level sync is correct and faster.
- **`sample` slows the game** (more with more threads): don't read speed from the
  seconds a profile was being taken.
- Compare runs at the same **game frame** (vsync), not wall time: a faster build is
  further into the game at the same second. `[run:tick]` lines carry host time `t=`.
- **Smooth is not the same as 100%.** A run can hold 100% of real speed and still look
  choppy. Count game flips against frames that reach the window (`[perf] gameframes`
  vs `shown`). Here the window thread latched each frame itself: it took the
  renderer's lock (held while a batch is drawn) and drew everything queued, including
  the next frame for the other buffer. It fell to 40-90 Hz and lost frames. Fixes:
  (1) draw queued primitives before presenting only if they write a displayed page;
  (2) pick frames up on a presenter thread, so the window just uploads the newest one at
  the display's rate. After that, every game frame reached the screen in gameplay.
  (3) Not just the newest: a player's 60 Hz window still lost a third of the frames
  in places, because after a slow pick-up the next one followed at once and a frame
  was "newest" for a few ms. Queue picked-up frames (a repeat of the same buffer
  replaces its copy, at most three wait) and show them in turn: 98-99%.
- **Sound: pull, don't push.** Filling the output from the window loop (1024-frame
  blocks, missing samples zero-filled) turned every slowdown into crackle and every
  window hiccup into a gap. Pull from the audio device's thread (raylib stream callback)
  through an elastic buffer: ~50 ms target, rate steering up to +-5%, fade out/in on
  underrun.
- **Measure the game thread's waits before optimising.** `[perf] ee vif1/gswait/paced/idle`
  splits real time into VIF1/VU1 work, waits for the GS worker, vblank pacing and idle,
  with no profiler distortion (`sample` cut the game to 40%). In Manhunt's slow cutscenes:
  vif1 60-65%, gswait 15-23%, idle 0: saturated, not blocked.
- **Don't make the CPU wait for the GS at every privileged access.** Each GS privileged
  register access (and the sceGsPutDispEnv flip stub) waited until the GS worker had taken
  every queued packet. Queue display register writes behind the drawing instead
  (applied in order, the presentation shows those values), let CSR/SIGLBLID reads return
  what the drawing has reached (hardware never waits; games poll FINISH/SIGNAL), and bound
  the lag to two vblanks. gswait went to 0; gameplay to 100% with every frame shown.
- **Measure that lag bound from the oldest flip still queued, not from the last one
  applied.** "Wait if this write is more than two vblanks after the last applied one"
  made the *second* register write of every flip wait, after any 3-vblank frame, until
  the whole previous frame was drawn; the waiting thread was the DMA worker, so VU1 work
  stopped while the GS drew, and the next frame was slow again (a sticky slow mode:
  25-26 frames/s, DMA worker 24% blocked, neither worker busy). Wait only while a
  display write from more than two vblanks earlier is still queued: 30 frames/s there.
  Found with the frame timeline (`PS2X_FRAMELOG=start:secs`, section 5): per frame,
  VU1 time vs. time the worker sat in display jobs.
- **Let the GS worker take the next packets while a batch draws.** Queued batches were
  drawn band-parallel, but the GS worker waited for the bands before reading on. Launch
  the bands asynchronously (one batch in flight) and wait only where something needs
  their pixels: a texture, CLUT or transfer reading pages the batch writes, the next
  batch, presentation. Scene 2: 25.2 -> 28.1 frames/s.
- **Sample textures from the decoded copies.** The GPU redraw already decodes every
  texture to RGBA8 (cached by content); the software sampler reads those texels too
  instead of swizzle + CLUT per texel (not with a feedback/region-clamp draw). Exact
  (`PS2X_GS_TEXCHECK=1` found no difference), scene 2 28.1 -> 29.0 frames/s.
- **Report big VIF1 transfers finished at PS2 time, not host time.** Manhunt's heaviest
  intro cutscene kicks a 3.5 MB VIF1 transfer right after a vblank and waits for it
  before kicking the next frame at a later vblank: done within ~15.5 ms means 2 vblanks
  per frame. Its VU1 work is 3.1 M cycles (10.6 ms on a PS2, `PS2X_FRAMELOG` now logs
  VU1 cycles per job) but ~23 ms on the host: 20 frames/s, while the host had time to
  spare over the frame (23 of 33 ms). Transfers >= 256 KB are now reported finished
  (DMAC interrupt, D_STAT, CHCR) once their PS2 time has passed (VU1 cycles per byte
  learned from the previous ones), and the worker finishes them behind the game; later
  transfers and the display flip queue in order, only the running transfer may complete
  early (at most one behind), and EE access to VU1 memory or VIF1 registers still waits
  for the worker. Cutscene at 30 frames/s, same pictures. `PS2X_VIF1_PS2TIME=0` waits
  for the host. Lesson: measure the PS2 time of the work before optimizing it (here the
  PS2 was 2.2x faster than the translation; 20 frames/s was not the original's speed).
- **When the GPU picture is shown, don't draw it on the CPU too** (section 11c, "GPU-only
  drawing"): scene 2 at a locked 30 frames/s with ~1.2 cores busy instead of ~5.4.
- **Let the frame's VU1 work run two frames behind (2026-12-06).** With widescreen the
  warehouse frames need ~30 ms of host VU1 time (of 33), with spikes to 35-47 ms; with
  only the running transfer allowed to complete early, each spike cost a vblank (40-48
  game frames per 2 s in two of three runs). Now the transfer queued behind it may also
  complete at its PS2 time once the running one has (`PS2X_VIF1_AHEAD=1`: as before),
  and the display write lag bound follows (2 vblanks per transfer ahead, else the game
  waited on its flip). Same route: 60 game frames per 2 s in all three runs; the
  regression pictures unchanged. Costs at most one more frame of delay while the worker
  catches up.
- **Where the time goes, 2026-12-10 (engine 0d16ce1, 4x GPU picture, widescreen, pack on).**
  The player's last four sessions (2.6 h, 2-s `[perf]` windows): 94% of 3D play at 30
  frames/s, 3.5% at 20-25, 2.8% at 25-29; speed 100% except glitches; 45 of 61 sound gaps
  fall in the slow windows. Slow windows: VIF1/VU1 worker 74% busy (56% at 30), game thread
  still paced 76%, GS wait 0, picture wait 0: the 3D vector unit sets the limit. Frame log
  of the heavy opening cutscene (900 frames): host VU1 time is **2.16x the PS2's** (17.0 vs
  8.1 ms a frame at p50, 27.8 vs 12.5 at p90, peak 34.7 vs 16.7). `sample` of the same
  stretch, busy share per thread: DMA worker 79% (translated VU1 blocks most of it,
  `processVIF1Data` 10%, `VU1Interpreter::run` dispatch 4%, `progressXgkickCycles` 2%,
  condition-variable signalling 2%), GS worker 39% (texture uploads/tracking ~45% of it,
  packet parsing and vertex kicks the rest), game thread 34% (IOP interpreter ~6%, SPU2
  mixing, scheduler bookkeeping, DMA chain copies into job vectors ~3%), main/window thread
  23% (a quarter of it in the GL driver). Parked GCD workers show `start_wqthread + 0`:
  not work. Release builds are -O3 with LTO, no PGO, generic arm64 target.
- **A performance test set before optimising (2026-12-10, `tools/perf.py`).** Three
  routes (opening cutscene, scene 2 walk, a Mall save state loaded at 16 s with
  `PS2X_SAVESTATE_AT=load:16` from a copy of the player's state), each measured in a fixed
  window: share of 2-s windows at 30 fps, lowest speed, sound gaps, the frame log's 3D unit
  time per game frame on the Mac and on a PS2 (ratio = the translation's cost), the 3D
  worker's busy share, CPU cores (ps cpu time over the window) and memory. Interleave the
  builds route by route (drift hits all alike), and judge by the Mac/PS2 ratio of the 3D
  work, which stays put when the content differs a little between runs. A movie upscaler
  in the background pauses while a binary whose path starts with the play copy's runs:
  measure clones named `recomp/play/ps2EntryRunner.perf-*`, removed afterwards. A relative
  `--runner` failed silently at first: the game starts in recomp/game.
- **What paid, measured (3D Mac ms per frame p50, ratio to the PS2's time):** base 17.8 /
  14.4 / 23.6 ms (x2.16 / x2.26 / x2.16 for cutscene / scene 2 / Mall).
  (1) VIF1 UNPACK fast path (no MASK, MODE 0, CL >= WL: one templated loop per format,
  `PS2X_VIF_UNPACK_CHECK=1` runs both and compares the 16 KB: 590k unpacks equal): ~7%.
  (2) Verbose-log switch off (per-vertex debug counters) and `-mcpu=apple-m4`: no
  measurable change on the 3D thread (kept, free). (3) An experiment that dropped MAC and
  status flags from every block (not exact) showed what the flags cost: x1.5-1.6, a
  quarter of the 3D time. A scan of all captured microcode: the status flag is never read,
  the MAC flag only by FMAND (59 of 60 images). So each block got an exact **lean
  variant**: no status bits; MAC flags only for the FMAC ops a reader can see (at a
  reader in pair k: the last FMAC op at or before k-4 and those in k-3..k-1; after the
  block: the last at or before n-4 and those in the last three pairs); the others store
  values only (exact path for denormal/infinite lanes and out-of-range products, which
  are what changes a value; zeros and FLT_MAX differ in flags only under round-toward-zero).
  Used per micro memory generation where nothing reads the status flag; the checker skips
  only the status bits: 2.7M blocks equal. Plus **known-normalised operands**: a lane last
  written in the block by an FMAC op, MAX/MINI, ABS or ITOF skips normalizeOperand (45% of
  the N/N4 calls). Together x1.74 / x1.81 / x1.69. (4) **Profile-guided build** (clang
  instrumented build, the three routes, `llvm-profdata merge`, rebuild with the profile;
  the instrumented build writes its counts every 10 s since test runs end with SIGTERM):
  x1.55 / x1.60 / x1.49, i.e. 11.8 / 10.2 / 16.4 ms. In all: the 3D work takes ~30% less
  time, the process 15% fewer cores (1.55 -> 1.29 at the Mall spot), the binary 224 -> 178 MB.
  A profile goes stale as the code changes: collect it again after big changes
  (`PS2X_PGO=generate`, then `use` with `PS2X_PGO_PROFILE`).
- **VU1 on several cores: tried, does not pay for Manhunt.** The unit of work: an MSCAL
  with the MSCNTs and VIF writes up to the next MSCAL (~170 per frame, most work in
  MSCNTs: RenderWare continues its program per batch with registers intact). Tests
  (each unit run again on a second interpreter, GS packets compared): scrambled VI, ACC,
  Q, P, I, R and flag registers change nothing; scrambled VF registers 17% of units;
  memory earlier programs wrote, poisoned, 77%; started from the state four units ago
  (what a helper thread would see), 2.5% byte-different, 1% in what the GS uses. So a
  speculative engine (`patches/experiments/vu1-units-speculative.patch`): helper
  threads run units from that stale state while recording live-ins (static per-block
  VF/VI/ACC read and write masks emitted by the VU1 translator; hooks on loads, store
  commits, XGKICK copies, Q/P/I/R and flag reads; status sticky bits and clip shifts
  rebuilt from the real start at merge; XGKICK lanes copied before being written patched
  into the packets; loads confirmed only when the register is read), units committed in
  order on the DMA worker, live-ins compared with the real state, else run again; GS
  output, PATH2/PATH3, display writes and completions queued in stream order. Exact
  (a check mode compared every unit with the old way: no difference), but in gameplay
  50-65% of units failed the comparison: the microcode reads slots the previous one or
  two objects left (loads ahead past the batch end, in-place conversion of padding
  vertices), values that never reach the GS. Run again on one core, that was slower than
  before (40-48 game frames per 2 s against 56-60). Making it pay would need tracing which
  values reach the GS, branches and addresses, and accepting non-identical "garbage" in
  VU1 memory.

---

## 7. macOS / environment gotchas

- **Never wake the display for test runs.** The player's Mac drives a TV over HDMI:
  waking the display (`caffeinate -u`, and `-d` is not safe either) switched the TV from
  another input to the Mac, or turned it on, at every test launch. The window used to
  fail without an awake screen because GLFW lists no monitor while the display sleeps
  (`cocoa_monitor.m` skips `CGDisplayIsAsleep` displays) and raylib 5.5 then gives up
  ("Failed to determine Monitor to center Window"). Fixed with a two-hunk raylib patch
  applied by FetchContent (`ps2xRuntime/cmake/raylib-no-awake-screen.patch` via
  `cmake/apply_patch.cmake`, idempotent): keep the window uncentered. macOS still draws
  windows on a sleeping (connected) display, so window shots work; the test tools only
  run `caffeinate -i -w PID` (system awake, display untouched). Check the display state
  read-only with `CGGetOnlineDisplayList` + `CGDisplayIsAsleep` (a 10-line C helper).
- Keep shell globs quoted under zsh (`no matches found` aborts the command).
- Never `rm -f $VAR/*` in scripts (blocked by the safety check, and dangerous when empty):
  use `"${VAR:?}"/*` or fresh directories.
- Don't name a helper script after a Python standard module: `tools/dis.py` shadowed
  `dis` for every script in `tools/` (Python puts the script's folder first on the path),
  so anything importing `inspect` ran the disassembler instead. Renamed `tools/eedis.py`.
- Regression check after engine changes: `python3 tools/regress.py run` replays the
  new-game route (timed in vsyncs), compares screenshots at fixed vsyncs with
  `recomp/regress/reference/` (sheet: reference | latest | differences) and summarises
  speed, sound gaps/drops, freezes and controller reads; `update` takes the latest
  shots as the new reference. The launcher backs up the memory card before every
  session (`recomp/cards/auto-<date>`, ten kept; `tools/card.sh load NAME` restores).

---

## 8. Manhunt-specific notes (useful for other RenderWare PS2 games)

- RenderWare's texture cache at `0x526c00` is a ring buffer whose lock entries sit at
  the top of the cache region; locking the full-screen effects render target each frame
  starved it. Fix (game override): give the effects target (512×448×32, raster
  `0x9bdb68`) a fake lock entry on a private allocation and point it at VRAM directly.
- Video mode 76 = 512×448×32 interlaced, reserving FBP 0–111.
- **The texture cache holds 960 KB** (pages 392–511; `0x526c00` +0x18 start, +0x1c size,
  in GS words). A 512×512×32 texture needs 1 MB, so it can never be uploaded and is drawn
  untextured. That hit the 20 Bonus Features pictures (`GLOBAL/PICS/BONUS/BPICn_E.TXD`)
  and five level maps (`PICMAP.TXD`, never loaded in play). Choosing an unlocked bonus
  showed a flat grey screen: the viewer (`0x36d8b0`) loads the file with `0x10bc40`, and
  `0x36dad0` draws it full screen tinted 180,180,180 (the grey). Fix (game override,
  2026-12-15): when RenderWare looks such a texture up by name
  (`RwTexDictionaryFindNamedTexture`, `0x42b778`, before its first draw), convert it in
  place to PSMCT16 (the same 512×512, 512 KB): raster depth/stride/format, TEX0.PSM and
  the extension's sizes (+0x28 bytes, +0x30 GS words). `gs_texture_pack::addAlias` keeps
  the 4x pack picture of the file's 32-bit texture for the converted one.
- **Hooking a function that waits on I/O:** a wrapper that calls the original and then
  works on its result silently does nothing when the original waits (disc reads, RPC).
  The scheduler unwinds the host stack (`EeDispatcherTransfer`) and resumes inside the
  original, which then returns straight to its caller. Hook a function that does not
  wait (a lookup), or do the work before calling the original.
- **Testing a fix on a save state first:** a state file's main memory is raw from byte
  0x20 (the EMEM section). Patching RAM in a copy (here the raster fields and pixels)
  and loading it with `PS2X_SAVESTATE_AT=load:25` showed the picture before any engine
  code was written.
- RenderWare's VU1 "uploaded code" tracker is the global at gp-0x5224 (`0x548a4c`):
  each pipeline compares it with its code packet (a `RET` chain of `MPG`s) and adds a
  `CALL` tag only when different. A dropped part of a chain therefore leaves every
  later batch running someone else's microcode.
- Gameplay starts around vsync 4500–4700 when menus are auto-pressed; the intro
  length varies between runs, so compare at fixed vsyncs.
- **Sound streams: Sony's MultiStream V6.2** (EE side ~0x3ac000-0x3b1000, RPC sid
  `0x12345`; IOP module 7 of `SYSTEM/ALL.IRX`). Every frame the EE calls the server and
  gets one 9-word record per active stream (stream number = bits 4-9 of word 1, "ready"
  = bit 31 of word 4); `0x3ae100` unpacks them into byte arrays per stream: state at
  `0x5e5d40` (0 = not playing), ready at `0x5e5dd0`. `SOUND_GetStreamInfo` (`0x3b02a0`)
  copies the ready byte to info+0x12. The execution code (`0x1bea70`) calls `0x379250`
  with the execution level: it waits for that byte on the stream in voice slot 12/13
  (vblank by vblank, up to 101), then sets its SPU channel volume (`0x3b1050`,
  SOUND_SetChannelVolumeSmooth, channel 32/33) and starts it (MultiStream command 0x2e,
  `0x3b00e0`); on timeout it stops every stream (`0x379430`). (Earlier read as a
  "stopper"; it starts the slot's stream.)
- **The delay at every execution start was that wait** (1.7 s at 5-11 frames/s, then a
  force-stop of all streams): the slot's voice line had already ended without ever
  being reported ready (our disc reads finish at once, so short lines load and end
  between two status reports; on the PS2 they are reported ready while they play).
  Fix (game override, `PS2X_MANHUNT_STREAMWAIT=0` turns it off): for that caller only,
  a stream that is not playing counts as ready. Executions now start at ~27 frames/s.
- **Vibration:** the pad update `0x3bd480` calls `scePadSetActDirect` only while one of
  its motor timers runs (ms left at gp-0x43E8 large and gp-0x43E4 small, large level
  at gp-0x43E0, buffer at gp-0x43D8; gp = `0x54dc70`; frame time in ms at gp-0x4BD4).
  `0x3bd850` / `0x3bd8c0` start the large / small motor, `0x3bd930` stops both; all
  check the game's Vibration option, the word at `0x5e0678` (1 = on). Executions do not
  vibrate (the scripted execution sent no motor command); the player's scene 2 state
  had the large motor last at level 185. To test: watch those words in a save state.
- **Execution sound (fixed 2026-12-06; player report "often no sound on execution
  cutscenes", found from their save state just before a silent one).** The game keeps
  the current weapon's execution sounds loaded (paused) in streams 12 and 13, voice
  slots 0/1 of its sound manager `0x5bcef0` (stream id +0x8D8/+0x8DC, 0xA0 = none;
  active +0x2474/8; loaded, not started +0x2480/4). `0x378b60` loads both for the
  weapon, `0x378f80` slot 0 again at the kill (both skip a slot already holding the
  right sound); the kill starts it through `0x379250`. When a kill ends the game stops
  both streams (command 5) and loads them again for the next kill. The stream whose
  sound just played was stopped as it ended; here MultiStream kept that stop pending
  (status word 0 low bits 0xc and the old play position, `PS2X_RPC_TRACE=12345
  PS2X_RPC_TRACE_WORDS=200`), and the new load on that stream died two vblanks later:
  not playing, never ready, while the bookkeeping said loaded. The next kill with the
  same weapon waited 1.7 s (the delay of the earlier fix, which then started it
  silent). Proof: clearing slot 0's id (`PS2X_FILL_AT`) made the game reload it, ready
  in 2 vblanks, and the kill had its sound. Fix (`PS2X_MANHUNT_EXECSOUND=0` off): before
  either loader runs, a slot whose sound is loaded but whose stream is dead is marked
  empty, so the game loads it again (at most once a second a slot). Root cause in the
  IOP emulation (why the stop stays pending) not found. MultiStream status records: 9
  words, stream = bits 4-9 of word 0, ready = bit 31 of word 3 (word 4 in 1-based
  counting); the command buffer is halfwords: (code, count, args...), e.g. 5 stop, 1
  load, 0x1e file, 0x2b, 0x2e. The `[IOP] unhandled import lgaud:22` lines before
  executions are harmless: the sound driver (IOP module 11) offers each loaded speech
  sample (ids 0x13d-0x2d3, "Ped Comment" loader) to the USB headset, handle -1 (none);
  with a headset (driver words +0x4604 handle, +0x4948 "speech to headset") it would
  also mute the TV voice (`libsd#5` volume 0).
- **Input gate** `-0x71FC(gp)` (`0x546a74`): while 0 the input events (`0x1eb460`: sticks
  and presses into `0x59bc60`, the frame's word in `0x59bc64`) are dropped, so neither
  pad-driven objects nor the scripts' `HasPadButtonBeenPressed` see anything (walking
  reads the stick elsewhere and still works). `CutSceneStart` (`0x2c3cd0`) sets it 0 and
  hides the HUD (`0x10b770(0)`; HUD flags `0x549318`, `0x547438`, `0x54b534/38/3c`, all
  1 in play); `CutSceneEnd` (`0x2c3e50`) restores neither. The player's update turns both
  back on each frame of its normal path (`0x330390`, `0x330400`).
- **Level scripts:** `LEVELS/*/*.MLS` carry their source (`SRCE` chunks; `SCPT` table:
  64-byte name, id, code offset; `CODE` = 32-bit words, opcode then operands). Interpreter:
  step `0x1d72f0` (opcode at code+ip; < 0x47 stack/arithmetic/jumps, 0x75-0x14b
  `0x1cd6e0`, 0x14c-0x1d8 `0x3129c0`, 0x1d9-0x305 `0x315ed0` with jump table `0x5342d0`),
  slice runner `0x1d70c0` (budget a1; -1 at level start = unlimited), yield check
  `0x1d7160`: mode `-0x4D50(gp)` = 1, 0.1 ms of `MFPC` a slice (`-0x4D4C(gp)` = 29491;
  mode 2, 12 instructions, is never set). Commands decoded: CutSceneStart 0x147,
  CutSceneEnd 0x148, LockPlayerMovement 0x1e0 (`0x1aa8a0`, player+0x6E4 bit 0x200),
  SetPadControlEntityRotation 0x2b6, SetCameraModeCrane 0x2b8, scriptHogProcessorStart/
  End 0x212/0x213, SetVector 0x183, GetEntity 0x76, MoveEntity 0x1e8, sleep 0x6a.
- **The scrapyard cranes** (SCRAP2: `CJ_CRANEBODY`, `CJ_CRANEBODY01`; player report
  2026-12-06: "can't move the crane or get out of it"). Using one runs the crane's
  OnUseByPlayer, the fuel tank's ACTIVATE, then UseCrane: CutSceneStart (input and HUD
  off) ... LockPlayerMovement(TRUE), SetPadControlEntityRotation(this, TRUE), and later
  `while bCycle do if HasPadButtonBeenPressed(PAD_TRIANGLE)`. Input comes back only if
  the player's update makes one more normal pass between CutSceneStart and the lock,
  which depends on the frames those three scripts land in relative to the use animation
  (the slices above): here it mostly did not. Fix (game override,
  `PS2X_MANHUNT_CRANE=0` off): LockPlayerMovement(TRUE) also turns input and HUD on (the
  cranes are its only users; a locked player with input off can do nothing).
- **Save list dates:** `0x380650` copies each save's `_Create` date (GetDir entry +0) into
  its slot; `0x380b40` prints it ("%02d %s %04d %02d:%02d:%02d", month 1-12 through
  table `0x539010`). After writing a save `0x380de0` stamps it: sceCdReadClock,
  sceScfGetLocalTimefromRTC (`0x3a8038`), sceMcSetFileInfo(flag 1) (section 3).
- **Widescreen (2026-12-06):** the game's own option (Settings > Video > RATIO: 4:3 /
  WIDESCREEN) is the word `0x5e0664` in the options block `0x5e0630` (copied into each
  save). Only `0x372d90` (apply video settings) and the menu read it: for widescreen
  `0x1c9850` sets two offsets, +0.04 across and -0.06 down (`-0x7388(gp)`, `-0x7384(gp)`;
  `0x1c9840` zeroes them), which the camera function `0x1c88f0` (each frame from
  `0x1c8b70`) adds to the base view window (camera +0x68/+0x6C, 0.7 x 0.546875; a base over
  1.9 resets to 0.7) before dividing by the zoom and calling RwCameraSetViewWindow
  (`0x422b78`); `0x1c9074` puts the base back after the frame. That is no 16:9: 19% wider
  and 11% shorter for a TV that stretches 33%, so everything came out ~12% too wide, with
  the HUD untouched. Callers of `0x372d90`: boot (`0x366404`), options reset (`0x370c28`),
  a save loaded (`0x381660`, after copying the save's options) and the video menu
  (`0x36b838`, return address `0x36b840`; the menu applies on every frame its cursor is on
  rows 1-3, so a choice applies at once). Override (`PS2X_MANHUNT_WIDESCREEN=0` off): the
  ratio is set to widescreen whenever settings are applied or a level camera runs (save
  states from before), unless the player picked one in the menu this session; while on,
  the camera's offsets are a third of the base width across and 0 down (Hor+: true
  proportions, more at the sides, the same height); the window shows 16:9 (movies 4:3
  inside it) and the GPU redraw narrows the 2D draws (section 11c).
- **Lamp glows measure their own visibility in the frame buffer** (light flare FX: init
  `0x341780`, table `0x5b3c60` of 80 x 0x58 bytes: entity, position at +0xC, flags; draw
  `0x342040` projects with the camera's view matrix, x/z*512 and y/z*448, and skips a lamp
  whose entity byte +0xDC is 0). In the scene's buffer, per lamp: a 16x16 untextured
  square over the lamp, a copy of those pixels to a spare corner (x 486-502 or 10-26,
  y 120-136), halvings down to one pixel, that pixel stretched over the glow's box (its
  alpha) and the glow texture drawn times the destination alpha. A lamp behind the
  crane gives a dark pixel and no glow. Moving any of those draws (here: the first
  widescreen redraw shifted where the copies read) makes hidden lamps glow.
- **Widescreen costs VU1 time:** the wider view holds more of the level. In the
  execution state's warehouse a frame's VU1 work went from 13.0 to 14.6 ms of PS2 time
  (under the ~15.5 ms that keeps 2 vblanks a frame) but from 27 to 30 ms on the host
  (one core, of a 33 ms frame): the host's spikes over 33 ms then cost a vblank, so some
  stretches ran at 47-55 game frames per 2 s where 4:3 held 60 (`PS2X_FRAMELOG`: the slow
  frames had big jobs of 35-47 ms host time and 14-15 ms PS2 time). See section 14.

---

## 9. VU1 ahead-of-time translation (reusable for any game)

The EE code is translated ahead of time by PS2Recomp, but VU1 microcode is uploaded
at run time and was interpreted. The same idea works for it:

1. **Capture:** `PS2X_VU1CAPTURE=recomp/vu1capture` makes the runner save every distinct
   16 KB micro-memory image a program runs in (`img_<hash>.bin`) plus the entry points it
   saw (`entries.txt`: program starts, resumes, JR/JALR targets). Play through the parts of
   the game you care about once. Manhunt: 60 images, but only **1,858 distinct blocks /
   15,040 instruction pairs**. The level added no new blocks after the intro, so coverage
   converges fast.
   **Ship it as a recipe, not as code:** the images are the game's code, but every
   byte of Manhunt's is somewhere in the ELF (RenderWare uploads microcode from DMA
   chains in the program: 0x800-byte MPG runs with 8-byte tags between them).
   `tools/vu1_recipe.py make recomp/vu1capture` writes `tools/vu1_recipe.txt`: per image,
   (image offset, ELF offset, length) copies (622 for 60 images, longest match first)
   and the entry points, plus the ELF's size and SHA-1. Every build rebuilds the
   images from the player's own ELF (`vu1_aot.py --recipe`, in tools/build.py),
   byte for byte; another ELF version stops with code 3 and the game interprets. Remake
   the recipe after every new capture.
2. **Generate:** `python3 tools/vu1_aot.py recomp/vu1capture PS2Recomp/ps2xRuntime/src/lib/vu/aot --parts 16`
   finds every block reachable through static branches (a block ends after the delay slot
   of the first branch or E bit, max 256 pairs) and writes C++ (~17 MB for Manhunt; compiles
   in seconds per file, most of the time is the LTO link).
3. **Run:** blocks are found by `(pc, pairs, FNV-1a hash of the code bytes)`, cached per
   pc until the micro memory changes (RenderWare re-uploads microcode hundreds of times
   a second, so the cache must re-identify cheaply). Anything not translated (new code,
   D/T bits, branch in a delay slot) falls back to the interpreter, so it's always correct.
4. **Check:** `PS2X_VU1AOT_CHECK=N` runs every Nth block translated, undoes it (state
   snapshot + store undo log), runs the same pairs in the interpreter, and compares
   registers, flags, pipelines, memory writes and GIF packets; it keeps the
   interpreter's result. `PS2X_VU1AOT=0` turns translation off.

Design rules that made it tractable:
- Generated code mirrors the interpreter's **fast mode** exactly: same stall computation,
  flag pipeline, Q/P, store and XGKICK timing, VI-branch backup and operand shadowing.
  Only the decoding moved ahead of time. Rare ops (EFU, RNEXT…) call the interpreter's
  own handlers.
- Port the decoder tables (`decodeUpperUsage/decodeLowerUsage`) one to one into the
  generator and keep them in step; the checker catches drift.
- Generated functions are members of `template<int> struct Vu1AotPart` befriended by
  `VU1Interpreter`, so they reach its private state without a public API.
- Use the same compiler flags as the interpreter (FMA contraction must match:
  write the same expression shapes, e.g. `acc + a * b`).

Result for Manhunt: the first check run compared **87.3 million translated blocks** with
the interpreter (boot into the intro's 3D) and found **no difference**. That's what
porting the decoder 1:1 buys. Checking every block is slow (each check snapshots the
in-flight XGKICK packet); use `PS2X_VU1AOT_CHECK=16` for long runs (a run into
gameplay checked 49.9 million blocks that way, again with no difference).

Speed (same scripted route, same 245 s): intro 27–39% → 56–68% of real speed,
gameplay 35–41% → 62%. After translation the profile showed the interpreter's
per-cycle `commitReadyPipelines` (13%) and the exact flag path for zero results (8%)
as the next VU1 costs; both are now inline in the translated code.

## 10. Idle polling loops: let the EE clock skip ahead

**Symptom:** the game runs below real time even though profiles show plenty of
"scheduler" time and little game code. `PS2X_DISPATCHSTATS=1` (dispatches per second and
the most-dispatched guest addresses) showed Manhunt making **11–14 million dispatches a
second, ~100% of them four addresses of one loop**: RenderWare's DMA-flush wait
(`0x4329a8` in FUN_004328d0, waiting for its packet queue to drain and a busy byte,
both set by interrupt handlers).

**Why it hurts:** each dispatch charges only `kGuestDispatchCycles` (8) EE cycles, so
spinning in the loop advanced the emulated clock at ~60% of real time: the game could
not even *wait* for the next vblank at full speed.

**Fix (generic hook, game-specific registration):** `runtime/ps2_idle_loops.h`:
`ps2xRegisterIdleLoop(pc, stillWaiting)`. When the scheduler is about to dispatch `pc`
and `stillWaiting(ctx, rdram)` says another pass would change nothing (no wait
callback set and the condition still true), it charges cycles up to the next scheduled
event (≤ 1 ms, never past an EE timer interrupt). That is what spinning would have done,
and host pacing still holds vblanks to real time. Register the loop in the game override
(`manhunt_overrides.cpp`); `PS2X_MANHUNT_IDLE=0` turns it off.

**For another game:** run with `PS2X_DISPATCHSTATS=1`; if a handful of addresses dominate,
disassemble them (`tools/eedis.py`). If it's a pure poll of memory that interrupt handlers
change, register it the same way. Any RenderWare game will have this same flush loop
(find it by its shape: D_STAT/VIF1 status check, `bc0f` loop, then a loop comparing
two gp-relative pointers and a byte, with an optional callback).

Two follow-ups that mattered:
- **The loop also spins inside its own translated function.** Backward branches in
  generated code call `eeCheckpointDue()` with `ctx->pc` already set to the branch
  target, so the scheduler's `checkpointDue` applies the same idle test (via the
  running context) — otherwise the skip only happens once the checkpoint finally
  returns to the dispatcher.
- **Pace vblanks without a debt.** Vblank host deadlines were `previous + 16.67 ms`;
  after minutes below real time the schedule lay far in the past, so once the game got
  fast enough it ran at 120–130% to "catch up" (fast-forward). Restart the schedule from
  now when it is more than ~6 frames behind (`EeScheduler.cpp`, VBlankStart).

**Charge a loop pass by its length, not a flat 32 cycles.** The emulated clock only
moves at checkpoints: 8 cycles per guest dispatch, 32 per backward branch in generated
code, idle skips; straight-line code is free. A 4-10 instruction loop thus cost ~3-8x
what it costs on the PS2. Manhunt's execution start makes ~7 million loop passes a
second for 1-2 s: at 32 cycles that is ~80% of the EE's emulated time, so the game fell
to 5-11 frames/s while the host sat idle ~80% of the time (`[perf] paced`): the tell
that the *accounting*, not the host, is the limit (`guest loops=` jumps ~15x, `calls=`
drops). Fix without retranslating: the generated code sets `ctx->pc` to the loop head
before the checkpoint, so the scheduler reads the loop from RDRAM once (the farthest
branch back to the head within 32 instructions, delay slot included), caches the length
per word and charges that (2..32). Never more than before, so nothing gets slower; busy
loops spin a little more per emulated millisecond (normal gameplay: same loop passes
per second, same CPU).

## 11. VU1 math four lanes at once (NEON)

After translation the hottest VU1 blocks were matrix transforms (MULA/MADDA/MADD with
loads). Per instruction the scalar code normalised 9–12 operand values, checked flags
lane by lane and computed product sticky bits lane by lane. The generator now emits a
NEON fast path (`A::N4`, `madd4`, `flags4`, `sticky4`, `store4` in `ps2_vu1_aot.h`)
for add/sub/mul/madd/msub with any operand form, and keeps the exact scalar code as
the fallback when any lane is zero/denormal/inf/±FLT_MAX or a product needs the exact
path. `vfmaq_f32`/`vfmsq_f32` give the same bits as clang's contracted scalar
`acc + a * b` (both fused, same rounding mode). Checked: 51.5 million blocks, no
difference. Gameplay went from 61–84% to 76–87% of real speed.

**Exact zeros are the common "special" case.** A fast path that sends every lane with
result ±0 to the exact slow path loses most of its benefit: transform code is full of
zeros (matrix entries, w components). A ±0 float result is certainly an exact zero for
add/sub of normal operands (a nonzero exact sum is ≥ 2^-149) and for mul/madd/msub when
a product operand is zero; then the flags are just Z plus the zero's sign. That removed
the ~13% of the game thread spent in the fallback (it showed up in `sample` as
`<deduplicated_symbol>`, the linker-folded cold functions). Gameplay 81–94% after this.

**Lazy flags:** flag entries don't need to wake the per-cycle commit; apply them in
order when an instruction reads flags, when the queue fills, before any other commit,
and at block end (leaving exactly the interpreter's state, so the checker still holds).

Small things worth copying: commit stores inline (not through the interpreter's
generic commit), gate per-lane stall checks on the register's max ready cycle (the
interpreter's own shortcut), never zero ring entries you are about to overwrite.

## 11b. VU1 translation: decide pipeline bookkeeping at generation time

Reading the compiled code of a hot translated block (`objdump -d
--disassemble-symbols=...`; `sample` folds the per-instruction offsets) showed ~140
instructions per instruction pair: ~45 for the FMAC flag queue (push an entry, pop the
oldest once 8 are queued), ~45 for stall checks, ready-time stores and the per-cycle
tick, ~25 for the actual math. Most of it is decidable when the block is generated:

- **Flags in locals.** A flag entry is visible after 4 cycles and every pair takes at
  least one, so an entry four pairs old is certainly visible. Keep each FMAC op's
  MAC/status/sticky in locals, fold the certainly-visible ones into "last MAC, last
  status bits, OR of sticky bits" (exactly what applying them in order leaves), and
  touch the real queue only where something can see flags: a flag read (FMAND etc.), an
  op that queues its own entry (CLIP, FCSET, FSSET, interpreter fallbacks) and block end,
  where the newer entries are queued with their own issue cycles. When anything is
  folded, everything already queued is older and visible too, so the order holds.
- **Stalls.** A result written at pair j with latency L is ready from pair j + L; one
  written before the block (latency <= 4) from pair 3; ACC results (latency 1) are ready
  for the next pair. Skip those checks. Store a VF ready time only if a read in the next
  three pairs or the block end could still wait for it. VI writes take 1 *or* 4 cycles
  (a newer write can be ready before an older one), so keep every VI store exact.
- The checker compares ready times by effect (`max(ready, cycle)`): a passed ready time
  waits for nothing, whatever its value. Everything else stays bit-exact (56 million
  blocks checked, no difference).
- Return values from out-of-line cold paths instead of writing locals by reference:
  captured locals live on the stack.
- Batching PATH1 (XGKICK) progress to the points where it matters (store commits,
  stalls, new kicks, interpreter calls, block end) is exact but gained nothing: the cost
  was the copying, not the per-cycle calls.

Result: Manhunt's heaviest intro cutscene needed 25.6 ms of VU1 work per frame, now 20.5.
**Frames are quantized:** there the game hands over one big VIF1 chain right after a
vblank and waits for it; under ~15.5 ms the frame takes 2 vblanks (30 fps), above it 3
(20 fps). Measure with `PS2X_FRAMELOG` per frame, not with average fps over a walk (the
walk drifts with frame timing and changes the view).

## 11c. Higher resolution: redraw the GS stream on the GPU (reusable)

The software GS cannot draw 4x the pixels in time (~50 ms of single-core work per heavy
frame already), so `gs_hires` keeps it as the reference and *also* records every draw
on the GS worker (registers, vertices minus XYOFFSET, the texture) and replays the
stream with OpenGL into scaled copies of the frame buffers (`PS2X_HIRES=N` /
controls.txt `resolution`). What it took for Manhunt to match the PS2 picture exactly
at 1x (check at 1x first, with window captures next to the native shots):

- **Render targets as textures.** A draw whose TBP0 is a frame buffer drawn earlier
  (same width, colour format) samples that buffer's scaled copy; everything else is
  decoded from VRAM with the software sampler's own fetch + CLUT code. Cache decoded
  textures by *content* (the game re-uploads the same textures every frame), with a
  fast path keyed by registers + VRAM page write versions + CLUT content hash.
- **raylib enables back-face culling.** The GS has none: half of every triangle strip
  and the full-screen copy fans vanished until culling was switched off for the replay.
- **Record state and primitive in one locked step**: the window thread takes the
  stream at any moment; a state index pushed separately pointed into the old stream.
- **Present the buffer shown at that point of the stream**, not the CPU-side display
  registers: Manhunt clears the old front buffer before its flip lands on the GS.
- **Feedback draws go primitive by primitive.** A draw reading the buffer it writes must
  see earlier primitives of the same run (light visibility is averaged down
  16->8->4->2->1 pixels in place): snapshot just the region each primitive samples.
- **The alpha test with AFAIL is two passes** (pixels passing, pixels failing). That
  doubled the 3D fill and halved the frame rate at 4x (unified memory: GPU load slows
  the CPU threads too). Skip the second pass when the draw's lowest possible alpha
  (texture minimum x vertex minimum) already passes: back to full speed.
- Rules copied from the software renderer: pixel corners (+0.5 scaled pixel), texels
  half a texel back for both filters, (Ct*Cf)>>7, fog >>8, stored alpha = A/128 so GL's
  DST_ALPHA is the GS's Ad; lines as one-PS2-pixel quads (no wide GL lines on macOS).

**GPU-only drawing.** While the scaled picture is shown, the software GS only records:
it skips drawing into frame buffers (the expensive part, ~4 cores in scene 2). VRAM then
holds stale pixels where only the GPU drew, which is fine until the game *reads* them
(a texture, a CLUT, a transfer to the EE). Track those pages (512-bit mask) and switch
CPU drawing back on for the session at the first such read (`[gs] drawing on the CPU
again ...`). Getting the check precise enough for Manhunt to never trip took:
- **Pages per primitive, not per state.** Mark the pages under each primitive's bounding
  box (frame, and depth when written). The scissor rectangle is often far taller than
  what is drawn (a 512-wide buffer with a tall scissor reached into a texture area).
- **Texels per primitive, not the declared texture size.** Movie frames are drawn from a
  1024x1024 texture whose extent wraps around VRAM onto the frame buffer; use the UV/STQ
  range (s/q is bounded by the vertices when q keeps its sign), through the wrap modes,
  with half a texel of tolerance at the far edge (v 0.5..480.5 touches row 480, past the
  uploaded picture, with weight 0). Only check per primitive when the state's full
  extent touches marked pages (cheap otherwise).
- **Keep drawing opaque fills on the CPU** (untextured sprites, no blend/alpha/dest-alpha
  test, no frame mask, depth test off or ALWAYS): cheap, and the pages they cover
  completely hold real pixels again. Manhunt clears all 4 MB of VRAM with one sprite.
- **Uploads and local copies make pages real again** (clear them from the mask).
- **A CSM1 palette is blocks CBP..CBP+3**; the generic "base not page aligned spills
  into the next page" rule wrapped from page 511 to page 0 (the frame buffer).
- **A 1x1 texture is a placeholder, not a read-back**: models without a texture use
  TEX0 = 0 (the frame buffer's first pixel), here as a near-black additive glow.

**Self-reading draws: share the region copies.** On macOS (GL on Metal) every
`glBlitFramebuffer` ends the render pass and submits the command buffer, waiting for it.
Copying the sampled region before each primitive of a draw that reads its own target
(the light glows) cost ~7700 submissions a second in a lit scene 2 street: the window
thread fell to ~15 updates/s (2-10 frames shown per 2 s) while the game ran at 30.
Group the primitives: one copy of the union of the regions they sample, until a
primitive samples where the group has drawn. Same picture, 60 of 60 frames shown.
Found from the player's save state in that street (`PS2X_HIRES_STATS=1` counts).

**Key the GPU's texture copies by content, not by decode (2026-12-06).** In the
scrapyard the game held 30 frames/s but the window showed as few as 39 of 60 per 2 s,
with single window passes of 100-190 ms (and each slow pass made the next one replay
more frames: a cascade). `[slowloop]` lines showed the redraw uploading and
mip-mapping hundreds of "new" textures per pass (up to 900, 77 MB). They were the same
pictures again: RenderWare moves textures around in GS memory, the decoded-texture key
includes the place, and the decode cache was cleared whole at 2048 entries, so each
move or clear gave a new texture id and the GL cache (keyed by id) a new upload. Keyed
by the content hash (already computed for texture packs): each picture is uploaded and
mip-mapped once. Also: drop decoded textures by age instead of clearing them all, and
budget texture-pack uploads by bytes (a 2048x2048 picture is 16 MB), not count. Result
on the same route: no pass over 50 ms during play, 59-62 of 60 frames shown. Left: ~20-60
self-reading runs a frame of 2-3 primitives (at most 8) still cost a copy each (10-19 ms
of redraw in the heaviest scrapyard frames); ordering a run's primitives by dependency
saves nothing, only reordering across runs (the whole frame) would.

**Widescreen in the redraw** (`ps2xWidescreen()`, set by the game override: the game
renders a 16:9 view into its 4:3-sized buffer and the window shows it at 16:9, each PS2
pixel a third wider). 2D draws laid out for 4:3 would come out a third too wide, so
before a batch is drawn the flat ones (depth test off or ALWAYS) are narrowed by 3/4:
- **HUD** (flat draws into a displayed buffer): grouped into elements (boxes that touch:
  2 px across, 10 px up and down, so a slider's - and + join its bar and a list's lines
  join); an element left of 40% keeps to the left edge, right of 60% to the right edge, a
  wide one (>= 15% of the width: text, subtitles) narrows toward the middle, a small one in
  the middle about its own centre. A draw that reads its own buffer is narrowed only if
  it reads the pixels under itself (then its source is narrowed too).
- **Scene buffer** (where depth-tested triangles go): only textured draws with a picture
  of their own, and **each glow about its own centre**: two triangles group only if they
  share an edge (one quad), small same-state pieces under 24 px (the camcorder's REC and
  timecode letters) group as text. Untextured draws, draws that read a frame buffer and
  lines up to 2.5 px tall (the camcorder noise, thousands of strips) are left alone.
- Left alone everywhere: pieces spanning >= 90% of the width or of the shown height
  (the presenter's line count, 448: the buffer's clip rectangle is 512 tall), i.e. copies,
  fades, the vignette and the clear drawn as 16 strips of 32 x 448; and other buffers
  (shadows, effect targets).
- Nothing is narrowed while a movie plays: the presenter shows it 4:3 (pillarboxed), so
  what the game draws over it (subtitles) stays 4:3 too. A normal window is resized once
  when the mode changes (not borderless or fullscreen).
- **What went wrong first (the player's report, 2026-12-06 evening):** (1) every frame
  starts with that clear in strips; touching everything, it merged the whole menu into
  one full-width group, which is left alone, so text was narrowed in some frames and not
  in others ("keeps switching between 4:3 and 16:9"); the noise strips did the same to
  cutscene subtitles and glows. (2) All glows of a frame overlap, so they formed one group
  narrowed toward a shared centre: each glow slid off its own visibility box (the
  stretched one-pixel alpha) and showed through other lamps' boxes as hard-edged
  rectangles: lamps behind walls "showing up". (3) The lock-on marker (`0x20cec0`,
  texture "lockon" at `0x54fa48`) is drawn into the scene buffer by the frame function
  (`0x1c8b70`, just before `0x3318c0` "gen_point" and the flares `0x341f60`), so it was
  pulled along with any glow or noise strip it touched. (4) Subtitles over movies were
  narrowed while the movie was shown 4:3.
  Lesson: judge grouping rules on many consecutive frames (`PS2X_WIDE_TRACE`), not one
  shot; anything animated (noise, flicker) changes the groups every frame.
Checked on gameplay, the camcorder cutscenes, subtitles, tutorial boxes, the main and
pause menus and the video settings page: the radar stays round, text keeps its shape.
Full-screen menu art (the main menu's background) is stretched.
Lesson: when changing how 2D draws land, compare *both* modes at the same vsyncs over
several runs. The glow regression showed only at some moments (lamps behind the crane,
flicker) and looked like a plausible lens flare.

**Window backlog: the picture froze while the game ran on (2026-12-07).** The player's
session froze the picture for good (sound and game went on; three episodes, the last
never recovered). Each window pass replays *everything* recorded since the previous
one, so once a frame costs more to redraw than the game's frame time (~70 ms at a
spot with ~38k primitives and 160-330 lamp copies a frame, against 33 ms) every pass
has more frames to replay than the last: 1, 2, 3, 6, 11, 21, 41, 88, 202, 550 frames,
a 38 s pass. A thread sample of the stuck process showed the widescreen grouping
dominating: it compared every flat piece with every other across *all* frames of the
pass (quadratic in the backlog). Fixes (PS2Recomp, `gs_hires*`, `ps2_runtime.cpp`):
- **Group per frame** (pieces carry the number of display changes before them) and in
  the scene only with the neighbour in drawing order (a glow's two triangles and the
  camcorder's letters are drawn back to back): linear in what is on screen.
- **The game waits for the window** (`Recorder::waitForWindow`, called by the GS worker
  before a display change): when the window has not taken the previous frame (its display
  change is still in the stream and primitives follow it, i.e. this change starts a new
  frame), wait, as a PS2 waits for its GS. Several display registers written in one flip
  count as one frame (Manhunt writes 4 display records per game frame, at the same
  primitive). The wait stops after 2 s at once, and is skipped while the window takes no
  streams (no take for a second and not mid-pass, e.g. while dragged). `[perf]` shows the
  time as `hdwait`. In normal play it never triggers (the window takes every ~5-17 ms).
  Cost when it does: the game itself slows (its other EE threads don't run during a host
  wait), and with a sustained overload sound gaps appear (a simulated 60 ms/frame redraw:
  14 frames/s, every frame shown, 78 gaps in 30 s). Still far better than a frozen
  picture; `PS2X_HIRES_AHEAD=0` restores the old behaviour.
- Test switch: `PS2X_HIRES_TEST_DELAY_MS=N` adds N ms per replayed frame. Without the
  wait it reproduces the freeze in seconds (a 12 s pass by t=17 s).
- Lesson: anything the window does per pass must be linear in the frames of the pass,
  and the pass must not be allowed to grow: a stall anywhere (texture bursts, a shot)
  otherwise feeds itself.

**Region copies by drawing.** Each `glBlitFramebuffer` on macOS commits the command
buffer and waits until it is submitted (`commitAndWaitUntilSubmitted` in the sample).
Copying by drawing (a triangle over the target, scissored to the region, `texelFetch` of
the same pixel) costs 39 µs instead of 56 µs per copy (CPU), not more: most of it is the
render-pass switch itself. The picture is identical. `PS2X_HIRES_COPY=blit` for A/B.

**Depth in whole steps: lamp glows vanished after a small move (2026-12-07).** The GS
truncates the interpolated Z to the buffer's integer steps before the test and the write
(the software renderer does `(uint32_t)z >= stored`). The redraw compared float depths
exactly. A lamp's visibility square sits at the bulb's depth: on the PS2 square and bulb
are within one step, equal, visible; in the redraw the bulb was a hair in front after a
tiny camera move and the glow and its light beam vanished and stayed gone (4:3 as well:
not a widescreen bug). The fragment shader now writes `gl_FragDepth = floor(z * 65535 +
0.01) / 65535` for 16-bit Z formats (the 0.01 absorbs float error near 1.0, ~0.004
steps). No measurable GPU cost (2.51 vs 2.52 ms a pass at the player's spot). Checked
against the PS2-sized picture at 9 moments of the player's save state: glow and beam in
all of them, as on the PS2 (before: gone from the moment after the move).
`PS2X_HIRES_ZQUANT=0` compares exact depths (old behaviour).

**Halvings only average on the PS2's grid: lamp glows flickered while walking
(2026-12-07 evening).** After the depth fix the player still saw lamps flicker (a ceiling
tube, from their save state: walking, the HD haze jumped between 37 and 100-125 in
brightness, frame to frame by 19 on average; the PS2-sized picture held 65-76). The
game's chain per lamp (`PS2X_HIRES_TRACE=n` with `PS2X_HIRES_TRACE_AT=seconds` lists every
primitive): a 16x16 untextured square at the bulb (depth GEQUAL, additive), a nearest
copy of it to (486..502, 120..136), four bilinear halvings 16->8->4->2->1 stacked above
it (each sprite reads 2 texels per pixel, sampling at the corner between them so the PS2
averages 2x2), then ~16 light boxes (the haze and beams) that stretch the one texel at
(486, 30) with nearest sampling and additive blending. At 4x each halving's sample point
falls exactly on one *scaled* texel centre, so GL's bilinear returns that texel: every
step keeps every other scaled pixel, and the final 4x4 block is 16 point samples of the
square; the boxes read one of them. The haze was the visibility of one point of the
square: all or nothing, jumping as the camera moves. Fix (shader `uNative`): a frame
buffer copy read with bilinear filtering while shrinking (>= 1.5 texels per pixel both
ways) is sampled on the PS2 grid: each scaled pixel takes the value at its PS2 pixel's
sample point (scaled pixel s*P samples at P: `uv + dFdx(uv)*(base - frag)`), bilinear
between whole PS2 texels, each the mean of its s x s scaled block. The halvings now average
the whole square (at 4x coverage, smoother than the PS2's), every scaled pixel of a PS2
pixel equal. Result on the same walk: 70-84, frame to frame 3.2 (PS2 2.5-5.8); this
morning's fence lamp unchanged. `PS2X_HIRES_NATIVE_REDUCE=0` for the old sampling.
Lesson: any effect that reduces a region by repeated bilinear halving (visibility,
luminance, bloom down-sampling) needs the native grid at a scale, else it degenerates
into point samples.

**Fewer region copies: keep what the snapshot still holds.** The light boxes are separate
draw runs, and each run of a self-reading draw took its own copy of the region it reads,
about 21 per lamp. The snapshot now remembers the regions copied into it, forgets any a
draw or upload into the surface touches, and a group whose read region is still held
needs no copy: 37% fewer copies in the lamp stretch of the player's walk (592 of 1592). Not
more: some boxes cover the visibility texel themselves and change it (as on the PS2), so
the next box must copy again. The player's slow frames (in their session log) are all copy
time: 113-280 copies a frame at 300-450 µs each (41-76 ms), against ~40 µs a copy in a
quiet spot, so at those spots each pass break costs far more (GPU work behind the CPU's
sync, likely). Next lever if still slow: fewer pass breaks per lamp (the four halvings
could be computed from the first copy in one draw).

**Stats.** `PS2X_HIRES_STATS=1` prints every 2 s: self-reading primitives and region
copies with their CPU time, the widescreen grouping (ms, pieces, pair checks), the
redraw totals (passes, display changes, the ones at new primitives = frames, primitives,
draw runs, ms, longest pass) and the GPU time of the replays (timer queries). `[slowloop]`
lines now also give copy ms, frames, draws and the widescreen ms of the slow pass, so a
player's log names the expensive part.

**What each scale costs (2026-12-13, Mac mini M4).** The player set `resolution = 6`;
their session kept full speed but its log had 16 window passes over 50 ms in 40 s (their
4x evening: 4 in 50 minutes, all loading). Measured with `PS2X_HIRES=N PS2X_HIRES_STATS=1
tools/perf.py run cutscene mall mallstart` (the GPU timer queries' busy share of the
window, and the longest replay pass; a 30 fps frame has 33 ms):

| scale (picture) | opening cutscene | Mall start | passes over 50 ms |
|---|---|---|---|
| 4x (2048x1792) | 37% busy, longest 27 ms | 49%, 19 ms | 1 / 0 |
| 5x (2560x2240) | 59%, 29 ms | 74%, 27 ms | 0 / 0 |
| 6x (3072x2688) | 81%, 61 ms | 91%, 64 ms | 11 / 31 |

At 6x the GPU is saturated in busy rooms: game speed and sound hold (the game never waits
for the window), but the picture stutters. The wait shows in `[slowloop]` as `frame`
(the upload of the small CPU picture blocks behind the queued GPU work) and `present`, not
in `redraw` (the CPU side, 10-20 ms). GPU time grew about with the pixel count (x2.25 from
4x to 6x, measured x1.9-2.2). On a 4K TV in widescreen the 512-wide picture is stretched to
3840 columns, so 6x still gains a little horizontally (3072 vs 2560 at 5x) while both have
more rows than the TV's 2160: 5x is the sweet spot here. Lesson: a scale setting is a GPU
budget; measure the busy share on the heaviest stretch before offering the top value.
What the eye gets (measured the next morning): the raw scaled pictures (`PS2X_HIRES_DUMP`, the shown
buffer picked by matching the CPU shot) of two of the player's save-state spots, scaled to
3840x2160 the way the window does it (soft mode: four bilinear taps half a source pixel
apart, separable) and cropped at TV pixels. Mean gradient as a fine-detail measure, four
crops: 4x has 1.9-2.4 times the PS2 picture's, 5x 15-24% more than 4x (thin lines and HUD
digits a little crisper, visible up close), 6x within ±4% of 5x. Compare looks at the
display's own pixels, not in a window shot: the test window (2560x1440) hides most of it.
(These GPU numbers are from before the hidden-surface fix below.)

**Drops at 5x: the GPU shaded every hidden pixel (2026-12-13).** The player played the
train yard and the estate at 5x and had "terrible drops": in their session log the game
itself fell to 17-27 frames a second while `[perf] hdwait` (the GS worker waiting for the
window) reached 1.5-1.8 s per 2 s, and `[slowloop]` put the window's time in `frame`
(15-50 ms). From their save states (cloned): the rainy yard at 5x 72-83% GPU busy with
bursts to 100% and an 18 fps dip, at 4x 42-57%. Three things, found in this order:
- **Two waits for the GPU in the window loop.** The window updated the PS2-sized picture's
  texture every pass although GPU-only mode never shows it (`gs_hires::gpuOnly()`): the
  update waited for the queued redraw, then the GPU sat idle while the next one was built.
  And image uploads into frame buffers were blits (a blit commits and waits on macOS); now
  drawn with the copy shader (`uOffset`/`uDivide`, nearest). Fewer bursts, same busy share.
- **A wrong theory, caught by measuring.** The pass trace (`PS2X_HIRES_PASS_TRACE`) showed
  ~18 region copies a frame (lamp visibility chains) on the 2560x2560 scene buffer, ~50
  target switches a frame, and a full-surface store and load per switch looked like ~85
  GB/s. But forcing 721 more copies per 2 s (`PS2X_HIRES_FEEDBACK_GROUPS=0`) added 19 ms of
  GPU time: 0.03 ms a copy. Apple's GPU handles these breaks cheaply; drop the idea.
- **The cause: `gl_FragDepth` in the shader.** The GS's whole Z steps (lamp fix, below) were
  done by writing `gl_FragDepth` in every draw, even as a no-op. On Apple's tile GPUs a
  shader that writes depth (or may `discard`) turns off hidden-surface removal: every
  covered pixel is shaded, so the cost grew with the scale. Experiment: without the write
  75% -> 53% GPU, without the discards as well 44%. Fix: 16-bit depth buffers do the steps
  in hardware. `checkDepth16` draws at known depths into a 1x1 target at start: depths
  within one step must compare equal (the GPU converts before the test) and the stored
  value tells rounding from truncation; the M4 rounds, so the vertex depth is shifted by
  -0.49 steps (round(z - 0.49) = floor(z + 0.01), what the shader did), with
  `GL_DEPTH_CLAMP` so the shift cannot clip a primitive at the far end. A surface's depth
  becomes 16-bit at its first draw with 16-bit Z (`useDepth16`); anything unexpected keeps
  the shader write. Draws without an alpha test use a twin program without `discard`
  (its uniforms must sit at the same locations, checked at start; GLSL 330 rejects `const`
  initialised from uniforms, which is how the first twin failed to build).
Results, same spots at 5x: GPU 77% -> 51%, 40% -> 31%, 63% -> 41%, the yard at 30 frames;
6x: opening cutscene 83% -> 72%, Mall start 96% -> 90% (still near the limit there).
Window shots unchanged on the Mall, zoo and opening routes (scene 2 drifted: a one-frame
difference during its load moves the scripted walk). Lessons: on a tile GPU never write
depth in the common shader, emulate integer depth with a matching depth format; keep
`discard` out of draws that do not need it; and time the suspect before redesigning it.

**Pop-in, window stalls and smooth 6x (2026-12-15).** Three things the logs showed after
the story was finished: textures turning sharp a moment after a level appeared, rare
0.2 s window freezes, and 6x judder in the busiest rooms. Measured first, each with its
own counter (all in the session log now):
- *Pop-in*: `[textures] pack` counts textures drawn as the original although their
  picture exists, and the longest wait. At the Mall start 120 of 143 popped, up to 1.8 s.
  Only 22 were still decoding: the rest waited for the 8 MB-a-frame upload budget, since
  pictures went on the GPU only at their first draw. Fixes: decode a level's pictures
  from its loading picture (`LEVELS/X/PICLOAD.TXD` is read ~4 s before SCENE1/MODELS),
  put decoded pictures on the GPU in spare window time before their first draw, 5
  decoders at utility QoS (7 at default QoS cut the title music for ~10 ms). Now 3-6
  pop, under 0.1 s. macOS's ImageIO decodes PNG only ~25% faster than stb_image: not worth it.
- *GL on macOS is slow where you would not expect it*: `glGenerateMipmap` costs the CPU
  10-16 ms for a 2048x2048 picture; giving `glTexImage2D` the levels one by one makes the
  driver reallocate (11-12 ms); allocating every level first (`glTexImage2D` with null,
  `GL_TEXTURE_MAX_LEVEL`) and filling them with `glTexSubImage2D` takes ~1.5 ms. Make the
  levels on the CPU (a 2x2 average, 16-bit lanes in one 64-bit add) on the decoder
  threads. Deleting a GL texture costs ~0.08 ms: the texture cache's sweep dropped ~2000
  at once after long movies (the 185 ms freezes); now at most 32 a frame. And attaching a
  depth buffer to a target that already has work stalls the driver (lazy depth buffers
  made the Mall's first frame 55 ms: reverted).
- *6x judder was the window, not the redraw*: at 6x the Mall start had 143 window passes
  over 20 ms in 65 s. GPU time by render target and draw kind (`PS2X_HIRES_GPU_TARGETS`,
  `PS2X_HIRES_GPU_CATEGORIES`) showed no single culprit: page 0 is the game's 3D scene
  buffer (8,800 primitives an update), then the camcorder composite into the display
  buffers. Pass breaks are cheap (the snapshot target's passes 0.05 ms each). The real
  waste: the player's display runs at ~100-120 Hz (192 window passes per 2 s in play), so
  each 30 fps game frame was painted 3-4 times at 4K. The window now repaints only when the
  shown picture changes (a flip, or a draw into the shown buffer; not every replayed
  stream: a game frame comes in several), or for a notice, the F1 panel, a shot or a resize,
  at least 4 times a second. Since then: no window pass over 20 ms at 6x, new pictures
  33-37 ms apart (`[present]`), the player's three heavy spots too.
- *Measuring without a GPU profiler* (no Xcode): GL timer queries over a whole update
  include the GPU's idle gaps (a fixed ~30 ms "longest pass" at any scale); split them by
  target or draw kind. The IORegistry's GPU utilization reads mostly 0 or 100: useless.
  With the display asleep, vsync does not pace test runs (the loop runs to 240 Hz), and
  `PS2X_VSYNC=0`'s software 60 Hz is too uneven to judge stutter: count late frames instead.

**README screenshots (2026-12-13).** `tools/readme_shots.py capture` plays regression
routes with window shots (`PS2X_SHOT_WINDOW`, the picture as the app shows it) at fixed
vsyncs, once per setting: default, `PS2X_HIRES=1` (the PS2's own resolution), the texture
pack off (a copy of controls.txt as `PS2X_KEYMAP`), `PS2X_MANHUNT_WIDESCREEN=0` (4:3). The
routes are deterministic, so the same vsync gives the same moment in every run and the
pairs line up exactly; `compose` crops them side by side into `docs/img/*.jpg` (JPEG 88,
4:4:4, about 0.9 MB for four). Pick bright, still moments without menus, subtitles or gore
from the routes' reference shots; a contact sheet of every route's shots makes that quick.

**Flat screens at 4:3 (2026-12-07 evening): a tape with two reels.** The player's
screenshot of the "Strapped for Cash" title card showed two reel hubs in the tape's
window (the PS2 shows one). Title cards, loading screens and menus draw the whole picture
once and then, every frame, only what moves (here the reels: an orange ring of thin
triangles, a black disc and the white hub, `PS2X_WIDE_TRACE`: 352 flat primitives, all
one group). In the first frame the reels were narrowed with the cassette around them, in
the later frames alone, so they landed elsewhere and the first frame's reels stayed under
them. Grouping per frame cannot be made consistent with a picture that persists. Rule now:
a primitive is narrowed only if its frame has drawn 3D (depth-tested triangles) by then
(counted across window passes: Manhunt draws the world first, the HUD after), and after 30
frames without 3D in a row the window shows the picture at 4:3 with side bars, as for
movies (`gs_hires_gl::flatScreen()`, `PS2X_FLAT_SCREEN_FRAMES=N`, 0 = never). The second
of delay keeps the TV static between camcorder shots from flashing side bars (checked on
the Mall's camcorder intro: no bars from the movie's end on). The pause menu keeps
drawing the 3D world (653 depth-tested draws in a paused frame), so it stays widescreen.
The main menu's art is no longer stretched. Lesson: a 2D screen that only redraws what
moves needs the same transform every frame; any per-frame heuristic eventually doubles
something.

**Flat screens switch by content, not after a second (2026-12-08).** The player saw
menus and the TV static start in widescreen for about a second, then turn 4:3 (the
30-frame delay). The mode is now decided per frame: 3D drawn (depth-tested triangles):
widescreen at once; a 2D layout and no 3D (a textured flat piece smaller than the screen:
text, logos, pictures) for 4 frames: 4:3; neither (TV static, grain, a black frame): keep
the mode, so the static after a 4:3 title card stays 4:3 and the static between camcorder
shots stays wide. It starts at 4:3 (logos, menus) until the first 3D frame. Two traps on
the way: (1) the TV static is not one full-screen quad but 175-668 small blended
triangles of a 32x32 noise texture (`PS2X_FRAMEDUMP` at the cut): pieces with textures of
32x32 or smaller don't count as layout; (2) subtitles drawn before an opaque full-screen
draw are covered: such a draw (ABE off) resets the frame's layout. Checked: logos, legal
text, loading screen, main menu 4:3 from the first frame; title card and following
static 4:3; scene 2's camcorder intro and its static cut wide (shots every 16 vsyncs).

**Text in texture packs: keep the words (2026-12-08).** The player: upscaled signs
"sometimes become gibberish". Upscalers invent letters at this size ("EMERGENCY EXIT" ->
"EMЕРCE CY FXIT", "BEER" unreadable). Reading the text with macOS's own recognizer
(Vision, `tools/ocr_text.swift`, built by `textures.py` with `swiftc`, nothing installed):
158 of 3445 textures carry confident text; ultramix kept the reading in 78, ultrasharp in
79 (no better), a plain Lanczos 4x + unsharp mask in 103. Rule (`textures.py text`, also
run after every `upscale` on the new pictures): a texture has text if its original and
its plain upscale read alike (a pattern the recognizer takes for letters reads
differently each time); its picture becomes the plain upscale when that reads clearly
closer to the original than the AI picture (+0.15 similarity: both readings are noisy,
"OPEN HOURS" read better in the AI one). 33 signs switched (`text_plain.txt`, skipped by
later upscales); checked by eye: all read as on the PS2, sharper.

**Smooth textures** (controls.txt `texture_filter`, T): mip levels made on a texture's
first smooth use and 16x anisotropic filtering, for bilinear 3D draws (not sprites).
Sample with `textureGrad` and the derivatives of the *unwrapped* coordinate: the
`fract()` used for repeat modes makes implicit derivatives jump at every seam (a line
of the smallest level). Keep the full-size alpha for alpha tests that drop pixels
(AFAIL KEEP) so cut-outs don't thin out with distance. At 4x most of Manhunt's surfaces
are magnified, so the visible gain is on distant fine patterns (fences, grates) and in
motion; no cost. Manhunt adds new film grain every frame: compare filters on averaged
frames of a still scene (16 window shots), not on single shots.

**Clamped textures read their edge outside the picture, not an average (2026-12-12).**
The player saw giant translucent red triangles in the corners of rooms (prison, then
the next level). Manhunt projects blood splats onto the world: each splat redraws the
wall and floor triangles under it with a 32x32 splat picture (8-bit, CLAMP, blended,
Z read-only) and texture coordinates from a projection. Where a wall is nearly parallel
to the projection they run far outside the picture (to ±3000 texels); the GS clamps them
to the picture's border, which is clear, so nothing shows. The GPU redraw sampled with
`textureGrad` and the derivatives of the *unclamped* coordinate: dozens of texels per
pixel picked the smallest mip level (1x1: the whole splat averaged, red and partly
opaque), and clamping a coordinate changes nothing at that level. About 100 splats over
one wall triangle painted it red. Fix (shader `fetchTexel`): along a clamping axis take
the derivatives from the clamped coordinate, and where a clamping axis is outside the
picture sample the full-size level (zero derivatives); repeating axes keep the unwrapped
derivatives. Found by: save states in front of the spots (clones loaded in tests); the
PS2-sized CPU picture (`PS2X_GPU_ONLY=0`, `vsync_*.png`) against the window
(`PS2X_SHOT_WINDOW=1`) at the same vsync (only the window had it); `PS2X_PROBE` on a
pixel inside a triangle (it now prints the pixel after each primitive): the splat draws
left the CPU pixel's colour alone; `PS2X_HIRES_PROBE` on the same pixel: the same runs
darkened it on the GPU; then the texel recomputed by hand from the probed STQ and the
dumped picture: every splat clamped to its clear border. **Trap:** switching off the
texture pack, or smooth textures, one at a time changed nothing, because pack pictures
are always mipmapped; only with both off did the triangles go, which pointed at mip levels.

**Texture packs** (`gs_texture_pack`, `tools/textures.py`): each decoded texture gets a
fixed content hash of its RGBA8 pixels and size, which names the dumped PNG and the
replacement. Stable across runs (two runs of the scene 2 route dumped the same 173
textures). Dump a texture only once it is used in three display frames (movie frames
are one-frame textures), on a background thread; convert the GS's alpha (0x80 = opaque)
to PNG's 255 and back. A bilinear replacement of any size samples with the same
normalized coordinate as the original (uv / size). Do *not* reuse the scaled-frame-buffer
formula there: it places texel centres for pictures rendered at pixel corners and would
shift an upscaled texture by a fraction of a texel. Point sampling uses that formula
(the scaled copy's own texels). Decode PNGs on a loader thread and upload at most a few
per window frame (a new place brings hundreds). A green-tinted 4x test pack showed 99.8%
of textured 3D draw runs replaced; a plain 4x pack against the originals showed no
offset.
- **Making the pack (2026-11-27):** Upscayl 2.15 (notarized app, its `upscayl-bin`
  is Real-ESRGAN-ncnn with the same options) via `tools/textures.py upscale`: 419
  textures in 4.5 min on an M4, 193 MB. Of its 7 models on Manhunt's photographic
  textures, ultramix-balanced (default) and ultrasharp keep the grit sharp;
  remacri invents cracks, digital-art flattens, upscayl-standard turns knit into
  stripes. Fonts, menus and subtitles came out clean. Two gotchas: `upscayl-bin`
  silently skips symbolic links in an input folder (copy the files), and cap
  pictures at 2048 px (a 1024x1024 menu texture became 4096x4096, ~85 MB of GPU
  memory, for a picture the 4x render never shows above 2048 wide). It keeps alpha.
  **Keep noise textures original:** the TV static between scenes is a 32x32 texture of
  random pixels (`ff96343ec844c031`); the upscaler painted a leafy pattern into it.
  Find such textures by near-zero correlation between neighbouring pixels and list
  them in `recomp/textures/keep_original.txt` (`tools/textures.py keep`).
  2026-12-06: the player's dumps (scrapyard, zoo) added 1995 textures; `upscale
  --only-new` did them in 17 min (pack: 2424 pictures, 786 MB). Screen new dumps for
  noise first (lag-1 correlation of neighbouring pixels < 0.25): 9 candidates, all real
  textures (grates, gravel, bark, a sign), none like the TV static.

**Take the textures from the game's files, not from play (2026-12-11)**
(`tools/txd_textures.cpp`, `tools/textures.py extract`). Dumping while playing covers
only what the player has seen, and it floods the pack: 3,381 of 4,996 dumps were one
full-screen damage overlay (`FE.TXD` `damageplayer`) whose alpha the game rewrites every
frame, each step a new content hash; 86 more of `damage16`, 25 were 1024x1024 read-backs
of screen memory. 2,344 of the 3,445 upscaled pictures were those: never drawn again.
Decoding the RenderWare texture dictionaries instead gives every texture in every
level at once: 161 `.TXD` files, 5,593 textures, 2,395 different pictures, in 8 s.
- **Decode with the engine's own GS memory code, then hash with its function.** The
  replacement key is a hash of the pixels as the engine decodes them, so any
  difference (palette order, alpha scale, swizzle) gives another name. The tool links
  `ps2_gs_memory.cpp` (call `GSMem::InitLookupTables()` first, or every read returns
  the same texel), uploads each texture into an empty 4 MB GS memory the way the game
  does, loads the palette as `LoadClutUnlocked` does, reads the picture back as
  `DecodeHiresTextureUnlocked` does and copies `contentHash` verbatim. Proof: every
  dump that is a real texture (1,496) has the same name from the files; the 3,500
  that do not are all the overlays, read-backs and seven other changing textures.
- **RenderWare PS2 texture natives** (platform `PS2\0`, chunk 0x15): name, mask, then a
  struct holding a 64-byte raster header (width, height, depth, raster format, TEX0,
  TEX1, MIPTBP1/2, pixel bytes, palette bytes, GS size, sky mipmap value) and a struct
  with the data. Raster format 0x20000 = the data carries GIF packets (A+D TRXPOS,
  TRXREG, TRXDIR, then IMAGE); without it the data is the bare picture (Manhunt's 512x512
  bonus pictures). BITBLTBUF is not in the packets (the game sets it at upload): infer
  the transfer format from the sizes. 8-bit pictures go up as 32-bit (half the width and
  height, buffer width TBW/2), 4-bit ones as 16-bit (same halving); TEX0's TBP0 and CBP
  are 0 in the file (assigned at load).
- **Small textures keep their palette in their own pages**: TRXPOS (0,64) under a
  128x128 8-bit picture, TEX0's CBP pointing there. Writing it there but loading the
  CLUT from the start of the buffer gave every 8-bit texture up to 128 wide one
  black picture (783 different pictures instead of 2,395). The palette is the same
  block-aligned rectangle wherever it sits: write it at the start of its own buffer.
- **Prune the pack against the files**: `tools/textures.py tidy` moves pictures whose
  hash no game file produces to `stale/` (reversible). Then dumping while playing is
  not needed (`dump_textures = no`): it only ever adds changing effects.
- Noise screen on the 1,292 textures new to the pack: 25 candidates, all real surfaces
  by their names (bristles, carpets, gates, gravel, grass, bars); the names in
  `files/index.csv` make this quick.
- **Prepare a level's pictures during its loading screen.** One loader thread decoding
  PNGs on demand meant every texture of a new level was first drawn as the original
  and popped in later. The game reads its level files by sector through the IOP
  (`sceCdSearchFile` only for movies), so the IOP now reads the disc image's ISO 9660
  directory once and names the file behind each read; `IopHost::noteDiscFile` reports
  when reads move to another file, and for a `.TXD` in `files/index.csv` the pack
  queues that file's pictures. 2-4 decoder threads, textures being drawn go to the
  front of the queue, unused preloads of the last level are dropped when another
  level's files are read, at most 1 GB waits decoded. Mall route, same build:
  without preloading all 143 upscaled textures were first drawn as the originals;
  with it 23 (8 of them menu pictures decoded right as the menu appeared), 15 of the
  ~133 at the level's start. `PS2X_TEXTURE_PRELOAD=0` turns it off. The
  `[textures] pack:` line (every 30 s) counts only textures from the game files
  (movie frames are textures too: the logo movies alone are ~800).

**Upscaled movies, offline (2026-12-10)** (`tools/movie_upscale.py`): the PSS movies are
MPEG-2 640x480 at 30 fps (flagged interlaced, progressive in content: ffmpeg `idet`
says 1397 of 1455 frames progressive: don't deinterlace). ffmpeg decodes the video but
not the sound: Sony's PSS keeps it in private stream 1 (0xBD), each payload behind a
4-byte prefix `ff a0 00 00`, starting with an `SShd` header (size 24; type, rate,
channels, interleave as little-endian u32; type 1 = 16-bit PCM LE: all 21 Manhunt movies
are 48 kHz stereo PCM with 512-byte interleave, *not* PS-ADPCM) and `SSbd` (body size);
the channels take turns in 512-byte blocks. Sum of payloads matches the header exactly.
Models on these frames (heavy MPEG blocking plus a baked-in scanline overlay):
upscayl-lite-4x removes the blocking and keeps the scanlines, 0.6 s a frame on an M4;
upscayl-standard looks the same at 6.6 s; ultramix turns block noise into scratches;
remacri amplifies the blocks into geometric patterns. Pipeline that keeps disk use
small: ffmpeg decodes raw RGB to a pipe, frames go to Upscayl in batches of 48, the next
batch upscales while the previous is piped raw into HEVC VideoToolbox encoders, files
deleted as they go (at most two batches on disk). Convert RGB to YUV with the BT.709
matrix and tag it so (players assume 709 at HD sizes; ffmpeg's default is 601: a
colour shift). A split comparison (left original scaled plainly, right upscaled) is
built from the same RGB frames so both halves share one colour path. `--all` does every
movie not done yet (finished files are moved into place only when complete, so a stopped
run resumes cleanly) and pauses between batches while the player's game runs (the
upscaler takes the GPU the game needs). The game keeps no level order in a readable
file: the program's level-name tables are alphabetical (a disc file list).

**Verdict: not kept (2026-12-11).** The player watched all 21 and rejected them: the
style had changed completely. Manhunt's movies are rough on purpose: fine grain in
every dark area, camcorder noise, a filmed-on-tape look. An AI upscaler trained to clean
photos treats all of that as damage. Side by side on a still: the grain is gone, dark
walls become flat smooth paint, the noisy scanline texture turns into wavy streaks, and
blocky night lights become invented "buildings". The one-movie preview did not settle it.
Lesson for other games: AI upscaling suits clean CG movies, not stylised or deliberately
degraded footage. Before upscaling a whole set, ask the player about the *style* (not the
sharpness) on the darkest, noisiest shot at full screen. For rough footage, leave it alone,
or remove only the compression blocks and scale plainly so the grain stays. The game
never used the upscaled files (they were a preview set), so nothing in the runtime changed.

## 12. Working alongside a player

- Test runs and rebuilds while the user plays make the game laggy (two copies share the
  CPU) and can crash it (the linker rewrites the running binary). Keep a separate
  play copy: `cp -c` (APFS clone, no extra disk space) of the last *checked* build into
  `recomp/play/`, and a double-clickable `play_manhunt.command` that runs it.
- Leave checker runs out of speed statistics (they run every checked block twice).
- **Test runs play through the player's speakers.** Broken sound under test (here: movie
  sound as full-scale noise) is loud and alarming, at night too. `run_boot.py` mutes
  them (`PS2X_MUTE=1`, raylib master volume 0; the sound path still runs and is
  measured); `PS2X_MUTE=0` to listen.
- **Test runs must not touch the player's memory card.** Every scripted boot starts a new
  game and the game autosaves, so it could overwrite the player's progress. `run_boot.py`
  points `PS2X_MC_ROOT` at `recomp/testcard/mc0` (made once as a copy of the player's).
- **Record the player's sessions:** the launcher runs the game under `script -q LOG`
  (part of macOS: keeps a terminal for the game, so output stays line-buffered) into
  `recomp/sessions/`, keeps the five newest, and prints which engine commit the play copy
  is (`recomp/play/BUILD.txt`, written by `tools/update_play_copy.sh`). A stall watchdog
  prints `[stall]` with the emulated CPU's PC when no game frame has run for a second.
  Keep per-frame log lines out (they made logs ~15 MB/hour; now ~5).
- **Save states (F5 saves, F9 loads; prototype).** A recompiled game keeps most of its
  state in guest memory and thread contexts (this scheduler unwinds to its dispatcher on
  every thread switch), so a save state is mostly memory plus a short list of host-side
  structures, if you take it at a quiet moment: between dispatches, no handler or
  callback pending, no thread in a wait that holds a host closure (RPC, disc read,
  movie), DMA worker idle, GS synced, IOP between instructions with no RPC in flight.
  Turn waits that hold closures into data where cheap (the generated "wait N vblanks,
  resume at pc" now stores its pc). Re-base host-time deadlines on load; keep the
  current state and put it back if loading fails. ~42 MB, 15-25 ms. Verify by loading
  back into a cutscene and comparing frames taken at the same vsync in both timelines
  (`PS2X_SAVESTATE_AT=save:S,load:S`; shots retaken as `vsync_N_load1.png`); a static
  gameplay scene proves nothing. Not covered yet: the kernel stand-ins' own tables and
  the host allocators. Memory card copies at the game's own save points remain the safe
  way to keep progress (`tools/card.sh`).
  **Four slots, kept between sessions (2026-12-11):** F6 picks the slot (remembered in
  `slot.txt`), F5/F9 save and load it; slot 1 keeps the first version's file name
  (`quick.ps2state`) so the player's state stays where it was, the others are
  `slotN.ps2state`, each with `slotN.txt` (when it was saved) for the on-screen line.
  A state is written to `.new` and renamed, so a failed write keeps the old one; a
  state that does not fit the build fails the section checks and the game goes on
  from where it was (the backup taken before loading). Checked across processes: slot 2
  saved in one run and loaded from the main menu of a fresh one gave the same pictures
  at the same vsyncs (0.01% of pixels apart: camcorder grain); the player's state from
  two days and four engine builds before loaded as slot 1 and ran at 30 fps. Loading
  is refused while a movie plays (the message says to skip it and press again);
  `PS2X_SAVESTATE_SLOT=N` picks the slot in tests.
  **Bug reports come with states (2026-12-12):** the player saved slots in front of a
  visual glitch. Test from clones (`cp -c`, copy-on-write: no space, the player's files
  can't change) in a scratch `PS2X_SAVESTATE_DIR`, with a copy of the card and the
  player's `controls.txt` as `PS2X_KEYMAP` (their resolution, pack and filter); load at
  25 s and shoot at the slot's vsync + 130.. (the `[run:tick]` line before "Saved in
  slot N" in the session log gives it). The glitch was on screen in the first shot.
- **The PS2 look on a big monitor.** On a TV the picture was soft; scaled 4-5x the raw
  frame shows every stair-step, and the GS's own edge antialiasing (AA1) is not used by
  Manhunt (count it before emulating it). A small blur while scaling (four bilinear taps
  half a source pixel apart) looks like a TV and keeps text even; FXAA alone breaks up
  text over scanline effects, so offer it only together with the blur. Let the player
  switch (G here) and show the mode's name on screen.
- **Ask about the display.** A 120/144 Hz monitor shows a free-running 60 Hz loop with
  judder; present on new frames in step with the display (vsync hint). 120 Hz shows a
  30/60 fps game evenly; adaptive sync ("Variable" refresh) is best.
- **Tell the player which key is which button.** Manhunt's save-point prompt is
  "Do you wish to Save? △ YES □ NO", not ✕/○; a player mashing X skips it, nothing is
  written, and it looks like saving is broken. Check the `[MC]` lines before debugging.

### Mac app (2026-11-26)

- `tools/make_app.sh` builds `Manhunt.app` in the project folder (not in git): an
  Info.plist, a drawn icon (PIL + macOS `iconutil`) and a launcher script that stores
  the project path, so the app can move to Applications or the Dock. Its script
  `exec`s `tools/launch.sh`, which `exec`s the game: one process, so one Dock icon
  with the app's name. macOS asks once for access to the Desktop folder.
- `tools/launch.sh` is shared with `play_manhunt.command` (`--terminal` keeps the
  output in Terminal via `script`): card backup, `controls.txt` (made from
  `tools/controls_default.txt` once), session log. Without a terminal the runner
  line-buffers stdout itself, so the log keeps its last lines.
- Controls: `PS2X_KEYMAP=controls.txt`, `action = KEY, KEY` lines, forgiving key names,
  mistakes reported in the log and the default kept. Fullscreen: Cmd+F or the bound key
  (F11) toggles raylib's borderless window over the whole screen (no display mode
  change); `fullscreen_at_start = yes` or `PS2X_FULLSCREEN=1`.

- **Controllers:** GLFW's controller id ends with the firmware version (an Xbox Series
  pad on firmware 5.23 is `030000005e040000130b000023050000`), and its database only
  lists the versions known when it was written. An unknown id is still "present" to
  raylib but every button reads as up. Fix: `SetGamepadMappings` with the same layout
  for the whole version range, read keyboard and pad together, and log each controller's
  id and whether it is mapped (`[pad] controller 0: …`). To check what GLFW sees, a
  20-line test linked against the build's libraylib.a prints `glfwJoystickPresent`,
  `glfwJoystickIsGamepad` and `glfwGetJoystickGUID`.
- **Vibration (2026-11-28, reusable for any libpad game):** the game asks
  `scePadInfoAct(port, slot, -1)` for the motor count (2), sets which byte of the
  6-byte actuator buffer drives which motor with `scePadSetActAlign` (Manhunt: `00 01
  ff ff ff ff`: byte 0 small motor, byte 1 large) and then sends the buffer with
  `scePadSetActDirect`. Small motor = on/off, large = 0-255. Keep the alignment per
  port and decode the buffer with it; don't assume byte order. Played on the Mac with
  GameController + Core Haptics (`ps2_rumble_mac.mm`): one haptic engine per handle
  (`GCHapticsLocalityLeftHandle` / `RightHandle`, else `Default`), each playing a
  **plain** pattern player (`createPlayerWithPattern`) with one continuous event of
  `GCHapticDurationInfinite` at the motor's level, started again when the level changes
  (16 steps); large motor on the left, small at ~0.6 on the right. **Not the advanced
  player:** on macOS 27 with an Xbox Wireless Controller the engines start but
  `createAdvancedPlayerWithPattern` fails with "Couldn't communicate with a helper
  application" (NSCocoaErrorDomain 4097); plain players, transient events and
  `playPatternFromData` all work. (SDL's MFi rumble uses the advanced player.) The
  game thread only stores the levels; the window thread applies them (and stops them
  after 0.5 s without an update, in the background and at exit, or a stalled frame
  buzzes forever). Log the error of every failing step and retry: the first version
  printed only "vibration not available". A plain `.mm` in a C++ target:
  `LANGUAGE CXX` + `-x objective-c++ -fobjc-arc` (CMake's `enable_language(OBJCXX)`
  failed in this project). The player's controller kept working next to GameController.
- **Debugging controller haptics without the game:** a 60-line Objective-C++ program
  (`clang++ -x objective-c++ -fobjc-arc … -framework GameController -framework
  CoreHaptics -framework Foundation`) that spins the main run loop until
  `GCController.controllers` has the pad, then tries each locality and each kind of
  player and prints every error, found the cause in two runs (the controller must be
  on). In the game: `PS2X_RUMBLE_TEST=1` plays 0.6 s of each motor once the controller
  is ready; the log shows `[rumble] … vibration on`, `vibrating (first time this
  session)`, `the game asks for vibration` and any failure with its error.
- **Mouse pointer:** raylib's `HideCursor()` hides it only while over the window, which is
  what a player wants in a window too (`hide_mouse = yes`, default).
- **A test run per level the player's saves reach (2026-12-11)** (`tools/regress.py`,
  routes `sceneN`): Load Game, the card, the save's slot, then the level's start with
  its movie skipped. The launcher's card backups (`recomp/cards/auto-*`) are pruned to
  the ten newest, so routes use fixed copies (`tests-*`). Three things learned on the
  way: the save list appears ~vsync 1400 with seven saves on the card (later than with
  three) and only takes a down press every ~60 vsyncs (presses 30 apart from vsync 1450
  were lost, and every slot loaded the first save); the list is in slot order; a save
  is either at a scene's end ("complete": loading starts the next scene) or mid-scene
  ("in progress": it continues that scene), so name routes by the level the log shows
  being loaded (`[textures] LEVELS/<dir>/... read`), not by the save's title. Take a
  shot just before the confirming press: it shows which save is highlighted. Standing
  still, some levels end in the failed-scene screen after ~40 s: shots after that are
  for looking at only.
- **zsh: an unmatched glob is an error that stops a `&&` chain** (`rm -f dir/vsync_*.png`
  with no shots left meant the test run never started). Run such scripts with `bash -c`.
- **Every scene, reached or not, through Select Scene (2026-12-11)** (`tools/card_unlock.py`,
  routes `scene-01`..`scene-20`). Manhunt's saves (`MANHUNTn.SAV`, 69,292 bytes) have no
  checksum. From byte 228 there is one 176-byte record per scene (24: 20 story scenes and
  the bonus ones): a 32-bit "completed" flag, then the star rating (a byte) and the
  scene's statistics (weapon names in ASCII and so on). Found by searching 32 different
  saves for the star ratings the menu showed (2 and 1 for scenes 9 and 10); byte-level
  diffs between saves were useless (most of a save is the level's state). Setting the
  flag (and one star where there were none) on a copy of the card makes Select Scene
  offer all 20. Select Scene: four scenes a page (two above, two below), opening on the
  page of the last scene played; down reaches the page tabs, left/right switch pages, up
  enters a page on its bottom-left scene, presses 60 vsyncs apart. Choosing a scene runs
  its intro (an in-engine cutscene, or the level's movie) and then the level.
- **Frame rates from regression runs are low by design**: they keep the CPU drawing
  the PS2-sized picture for their screenshots (`PS2X_GPU_ONLY=0`), so the Mall's
  start made ~45 game frames per 2 s there and 60 in `tools/perf.py` (route
  `mallstart`: 3D 11.4 ms a frame against the PS2's 7.3). Judge speed with perf.py, and
  only speed, sound gaps and freezes with regress.py. Memory at that spot: ~4.1 GB, of
  which level preloading is ~0.2 GB; most is the 4x texture pictures on the GPU.

## 13. Keeping the record in git

- Main repo (this folder, branch `main`): tools, notes, configs, dashboard data,
  profiles, and `patches/ps2recomp-manhunt.patch`.
- Engine: commit on a branch inside the PS2Recomp checkout (`manhunt-recomp`).
  Upstream's `.gitignore` already ignores `src/runner` (generated game code), so
  hand-written overrides there need `git add -f`; mark the generated
  `register_functions.cpp` `--skip-worktree`; exclude `src/lib/vu/aot/` in
  `.git/info/exclude`. A clean checkout still builds (empty VU1 block table fallback).
- Never commit the disc image or anything generated from it.
- **One engine for several games (2026-12-19):** the fork's `main` holds general work
  and each game has a branch of `main` plus its override file (see the fork's README
  and `NEW_GAME.md`). General fixes go to `main` first (a second checkout in
  `PS2Recomp/.worktrees/main`), then `main` is merged into the game branch. Check
  that `git diff main <game>-recomp` lists only the override file, and grep `main`
  for the game's addresses before publishing: four debugging traces from past
  investigations were still keyed to Manhunt's return addresses and IOP service id
  in general files (491 of 2,769 lines of a play log; one wrote a 4.5 MB memory dump
  into the game folder). The patch the build applies is still
  `git diff e563698 manhunt-recomp`; test it on a clean `git archive e563698` copy
  (`git apply` there, then `diff -r` against `git archive manhunt-recomp`).

## 14. In progress / open

- 2026-12-08: the player's 33-minute Mall session. (1) Drops: 34 of 983 2-s windows at
  20-22 frames/s, stretches of 5-10 s in the Mall's early areas: the window kept up
  (`loopmax` ~18 ms, `hdwait` 0), the game thread waited for vblanks ~80% of the time and
  did fewer loops and calls than at 30, VU1 share 69-76% (higher, 82%, in windows that
  held 30): the game paces itself to 20 when a frame's work lands just after the second
  vblank. Likely the VU1/GS completion the flip waits for (not covered by the VIF1 early
  completion); needs a save state at such a spot. (An earlier "window-bound Mall intro"
  was my mistake: Upscayl ran on the GPU at the same time.) (2) Executions: the game's
  tutorial text (JURY_T.GXT) says holding cross or square longer makes the execution more
  vicious (Hasty, yellow Violent, red Gruesome). Pad emulation
  reports held buttons and full pressure in press mode; untested in play (no state
  behind a hunter). (3) Flat screens switch by content (section 11c). (4) Texture text
  kept readable (section 11c).

- 2026-12-07 late: the player's first minutes in the Mall ("minor drops"): 50-56 game
  frames per 2 s for a few seconds in the busiest views, the window never behind
  (`loopmax` 17-24 ms, `hdwait` 0) and the dips exactly where `vif1` jumps (62-87%):
  VU1 work on the host. `PS2X_VU1STATS=1` on the Mall (movie, intro, gameplay) printed no
  `[vu1interp]` line: every program there is translated (the November capture still covers
  it), so it is the host's VU1 speed itself (section 6, ~2x the PS2's time). 1027 new
  textures from the player's dumps upscaled; 5 kept original (4 mostly transparent random
  speckle textures and one of grey vertical streaks, all with lag-1 correlation < 0.1).

- 2026-12-07 night: (1) the two reels on the title card: fixed by showing flat screens at
  4:3 (section 11c). (2) **"Another crash": stuck black screen at the start of the Mall**
  after finishing the zoo ("Strapped for Cash"): OUTRO_N.PSS (zoo2, ~10 s), the
  end-of-level save (MANHUNT2.SAV, fine), MALL_N.PSS (48 s), "18 Splines loaded", ~10 s
  of the camcorder intro's first shots (DMA high), then for good: frames of only a clear,
  the copy of an empty scene buffer, scan lines and grain (no 3D draws at all), no pad
  reads, no RPC calls to any server, one EE thread running (the other dormant), no
  semaphore or flag pending; the AI and entities still update every frame. The player's
  save state (taken while stuck) reproduces it; loading MANHUNT2 from the menu instead
  plays the same movie and intro fine (workaround for the player). Function sets (with
  `PS2X_CALLPROFILE` and the new `[callprofile:pairs]`): the stuck state runs 63
  functions the good intro never does (AI animation synchro "SetAnimSynchroNUM",
  0x2a5a70 -> 0x28a150 every frame, 0x2a80e0 -> 0x334e70) and misses the intro's camera
  work (0x19bf70, 0x2eb5f0 called only in the good run; the intro interpreter 0x19cb70
  runs in both). Same family as the "black world after a late movie skip" below: the
  camcorder intro stops at a camera cut and never ends. Next: a state from before the
  zoo's end (ask the player), then bisect where the paths part.

- 2026-12-07 evening: "lights are still off" (a save state near a ceiling tube): the
  halvings that average a lamp's visibility degenerated into point samples at 4x; fixed
  (section 11c, "Halvings only average on the PS2's grid"), plus fewer region copies.
  The player's session log names the frame drops: lamp copies, 41-76 ms a slow frame.

- 2026-12-07: the player's session report. (1) **The picture froze for good** while game
  and sound went on, after two earlier slow-picture episodes: the window's redraw
  backlog, made explosive by the widescreen grouping comparing pieces across all frames
  of a pass; fixed (section 11c, "Window backlog"). The spot itself (~38k primitives and
  160-330 lamp copies a frame) was not reached (the player's state is elsewhere): its new
  cost is unknown, `[slowloop]` now names the parts. (2) **Lamps flickering**: glows and
  their beams vanished after a small move in the scaled picture only; depth compared
  finer than the GS (section 11c, "Depth in whole steps"); checked on the player's state.
  (3) **The TV switched to the Mac at every test launch**: the test tools woke the
  display; never again (section 7). (4) **"Two tapes, one with each ratio" on a loading
  screen**: not reproduced on the Load Game path (scene 2 card and a copy of the player's
  card, title cards "Doorway Into Hell" and "Strapped for Cash", one squeezed tape in every
  frame, GPU-only on and off). The player's newest save is "Grounds for Assault
  (COMPLETE)", so they saw it on the end-of-level path; asked for an F5 state there.

- 2026-12-06 evening: **widescreen on by default** (player: "proper widescreen, not just
  stretched"; the game's own option rather than a separate toggle). Hor+ camera, the
  HUD and menus unstretched, movies pillarboxed, the RATIO option switches it live
  (section 8; redraw rules in 11c). Open: (1) **VU1 host time** is now the limit in busy
  views: ~2x the PS2's VU1 time on one core (30 of 33 ms in the warehouse), spikes cost
  a vblank. Options: let big VIF1 transfers run two frames behind instead of one
  (absorbs spikes, +1 frame of latency while behind), or run VU1 batches on more cores.
  (2) A 4:3 choice lasts the session only (the game's saves all say 4:3, so the saved
  value can't tell a choice from the old default).
  (1) is addressed by letting the frame's VU1 work run two frames behind (section 6);
  spreading VU1 over cores was tried and does not pay (section 6, with the experiment's
  patch). Still open: the host's VU1 speed itself (~2x the PS2's time).
  Player's first widescreen session (zoo): menu text flickering between shapes, subtitles
  shrunk, lamps showing through walls (save state), the lock-on "way off", artifacts:
  all grouping mistakes, fixed (section 11c, "What went wrong first"); checked on the
  player's state, the menu over consecutive frames, the reporter movie, the camcorder
  cutscene and the crane. The lock-on marker could not be shown (no gun in the states).

- 2026-12-06 afternoon: the player's report after two more sessions. (1) The crane could
  not be moved or left: input gate left off, fixed in the game logic (section 8, the
  cranes; tested from the player's save state in front of the crane: turns, magnet,
  △ out, HUD shown). (2) Save dates "showing November": `sceMcSetFileInfo` was a no-op
  and the clock local time (section 3); existing saves show their last-saved date. (3)
  Execution cutscenes often silent: the player then saved a state just before a silent
  one; fixed (section 8, execution sound). The player's first minute in the zoo
  (next scene): 60 game frames every 2 s after the intro movie, dips to 55 once;
  its 1995 new textures upscaled (section 11c).

- 2026-12-06: the player's scrapyard sessions (29 Nov, 5 Dec): "still some large fps
  drops". Window stalls from re-uploaded textures, fixed (section 11c; PS2Recomp
  413b3ee). Tested from a copy of the player's card ("Play" continues in the
  scrapyard). The scene 2 route's walk now takes another path after its first turn
  (frame timing; the GPU picture of the scene 2 save state is pixel-identical to the
  previous build): those shots are look-only. The player confirms in play.

- 2026-11-28: controller vibration and a hidden mouse pointer over the game (section
  12, "Vibration"; `vibration = no` / `hide_mouse = no` in controls.txt). The player's
  evening session: performance "much better" (busy spots fixed), but no vibration: the
  advanced haptic player fails on macOS; now plain players (PS2Recomp c54f698), tested
  on the player's controller with `PS2X_RUMBLE_TEST=1`; the player confirmed it works.

- 2026-11-28: player's scene 2 session. Window stalls in lit streets fixed (section
  11c). The stretches at 20 frames/s in busy spots (the game waiting in RenderWare's
  flush `0x4329a8` for its 3D data) are fixed by big VIF1 transfers finished at PS2
  time (section 6): the player's next session was "much better". Card with the
  end-of-scene-2 save: `recomp/cards/player-scene3`.

- 2026-11-27 evening: **reproduce a player's report from their save state.** States
  survive a restart (`recomp/savestates/quick.ps2state`, 42 MB). Copy it to a scratch
  folder and run with `PS2X_SAVESTATE_DIR=<copy> PS2X_SAVESTATE_AT=load:18` plus
  presses: skip the logo movie first (`15:X`), a load is refused while a movie plays,
  and press right after the load (the world moves on: at +4 s the hunter had turned
  and the attack became a punch). Tools that found the execution delay:
  `PS2X_RPC_TRACE=12345 PS2X_RPC_TRACE_WORDS=160` (the whole status reply: 16 words
  had suggested only two streams), `PS2X_CDTRACE=1` (every IOP disc read, timed),
  `PS2X_WATCH=addr,...` (guest words every 0.6 s; also needed for
  `PS2X_IOPTHREADS=1`'s IOP thread table).

- 2026-11-27 afternoon: smooth textures (mip levels + 16x anisotropic, on by default,
  T) and texture packs (dump, replace, Y; `tools/textures.py`), section 11c. The
  three regression routes' textures are in recomp/textures/dump; an upscaler is not
  installed yet (ask the player first).

- 2026-11-27: scene 2 performance, in three steps (section 6): batches drawn while the GS
  worker reads on (25.2 -> 28.1 frames/s), textures sampled from the decoded copies
  (-> 29.0), and GPU-only drawing while the scaled picture is shown (locked 30, ~1.2
  instead of ~5.4 cores; no stops on the intro, continue and scene 2 routes). Open: the
  presenter still converts the PS2-sized frame every vsync (~1.6 ms, unused while the
  GPU picture is shown); the window loop runs at ~200 Hz with the GPU picture.

- **Higher internal resolution: done (2026-11-27), section 11c.** 4x by default; matches
  the PS2 picture on all regression routes, movies included, at full speed. Original plan: The software GS draws ~6x the screen
  area per gameplay frame at ~4 ns per pixel (~50 ms of single-core work per frame,
  spread over ~5-8 band threads); 2x resolution (4x pixels) does not fit on the CPU.
  It needs a GPU renderer that redraws the frame's primitives at a scale. Manhunt's frame
  (`PS2X_FRAMEDUMP`, 512x448 PSMCT32 buffers): (1) 3D scene into buffer 0 (FBP 0, FBW 8,
  Z at ZBP 336 PSMZ16S, ZTST GEQUAL), 4/8-bit CLUT textures, bilinear, alpha test GEQUAL
  64 with AFAIL=FB_ONLY, blend (Cs-Cd)*As+Cd, fog; (2) a 256x256 shadow texture in buffer
  480 (silhouette triangles, a blur pass) projected onto the ground in buffer 0; (3)
  buffer 0 copied into the display buffer (FBP 112/224) with blend 0 0 As Cs (copy) plus an
  additive copy one pixel off (glow, Cs*FIX128+Cd); (4) HUD/overlays, (Cs*Ad+Cd) and
  additive modes; (5) buffer 0 cleared with sprites. So the GPU path must keep render
  targets (buffers 0, 480, 112, 224) as scaled surfaces and sample them when a draw uses
  that address as a texture, decode other textures from VRAM (cached by content), and
  emulate AFAIL=FB_ONLY (two passes) and destination alpha. Validate at 1x against the
  software output before scaling.

- 2026-11-26 evening: memory card entry order file (copied cards showed saves as
  EMPTY); a `scene2` regression route (Load Game, third slot, "Doorway Into Hell");
  the GS lag bound fixed (section 6): long scene 2 stretches at 25-26 frames/s now hold
  30. Remaining slow spots: VU1 work (~2M instruction pairs a frame in scene 2, ~7 ns
  each, DMA worker 55-65% busy) and bursts where the software GS falls behind (pixel
  work on ~5 cores: texture sampling 35%, pixel writes 24%, CLUT lookups 15%).
  **Executions** (player report: a delay before every stealth kill). **Fixed
  2026-11-27** (section 8, MultiStream): not CPU time at all but a 1.7 s wait for a
  voice stream that had already ended. Found by loading the player's save state in a
  test run (below) and following the hottest loop (`[loopprofile]`: a vblank-counter
  wait, `0x226308`) up to its caller. Lesson: if cheaper loop passes only make a hot
  loop spin *faster* (loop passes/s up 3x, frame rate unchanged), it is a wait: find
  what it waits for. The first look (kept below) blamed the camera code:
  the camera code
  (FUN_00328df0, prints "TVP WORKS NOW!") runs while the game shows 5-11 frames/s with
  the VU1 nearly idle and the game thread paced 85% of the time: the game uses more
  *emulated* CPU time per frame than it has, not host time. Suspect the flat 32-cycle
  charge per loop pass (section 10) on tight loops; the `[hitch]` call profile in the
  player's next log will name the hot code (a scripted route cannot sneak up on a hunter).

- 2026-11-26 morning: soft freeze in gameplay found and fixed (recursion vs. "pc
  unchanged" return rule, section 3). The scripted route now uses vsyncs and walks the
  player again. Next: later scenes from card snapshots, regression screenshots, card
  backups, Mac app polish; then higher internal resolution (asked by the player).
- **Solved 2026-12-11: the black world after a late movie skip, and (most likely) the Mall's
  stuck start after the zoo, came from the R5900 performance counter.** Manhunt's
  millisecond clock (word at gp-0x4BE4) is base + `MFPC` counter 0 / 294912 (the timer
  object's method 0x2517b0, the counter read as a signed number) and the game restarts
  the counter every frame, but not during a movie and the level load behind it. The level
  start (0x23ddd0) reads the timer before and after the load; when the two reads are more
  than 2^31 cycles (7.3 s) apart, the second is negative, the clock starts at about -6 s,
  and the intro's camera events, which fire when "now > last + interval" with the clock
  read as unsigned, get stamped ~4.3 million s and never fire again: the camcorder intro
  stops at its first camera cut. The skip window was where the load outlasts 7.3 s since
  the counter's last restart; the engine's 32-bit counter wraps every 14.6 s, so a 48 s
  movie (the Mall's) lands in a bad half or not depending on timing. Fix: the counter
  holds at 0x7FFFFFFF (`ps2xSetPerfCounterSaturates`, opt-in per game; Manhunt turns it on,
  `PS2X_MANHUNT_PERFSAT=0` off); the late skip now plays like the early one (route
  `intro-lateskip`). How it was found, in an afternoon: wrap the suspect game function
  with an override that logs its records only when they change (`PS2X_MANHUNT_INTROLOG`:
  0x19cb70's per-character event list stopped advancing at the first cut), find the
  writer with `PS2X_WRITEWATCH`, read the queueing code's condition, print the clock and
  stamps every vsync with `PS2X_WATCHV` (the clock went negative), `PS2X_WRITEWATCH` on
  the clock, read its initialisation, follow the timer object's vtable in a
  `PS2X_RAMDUMP` image to the `MFPC` read. Lesson: when a game's scripted sequence stalls
  only for some timings, watch its clock first. The earlier notes (below) had read the
  float at +0x6F0C as a timer: it is a character's height, raised to eye level.
- **Was open: black world in the new-game intro after a movie skip in a narrow window.** New
  game (card snapshot `scene2`), X at vsync 880 and 1200, then skip the reporter movie
  with X between about vsync 1612 and ~1750 (4-6 s into it; 1600 and earlier, or 1760, are
  fine; the band moves a little with `PS2X_PCM_OFF=1`), and let the "Born Again" title
  card play: from the first camera cut of the camcorder intro the 3D world is not drawn
  (HUD, subtitles, camcorder overlay are; VIF1 load ~18% instead of ~50%), the intro
  never ends (overlay stays). Deterministic. Ruled out, each by an A/B run: NaN/Inf in
  RAM; queued movie sound callbacks; the movie sound path (`PS2X_PCM_OFF`); the DMA
  worker (`PS2X_VU1_ASYNC=0`); the DI rule (`PS2X_DI_HOLDS_IRQ=0`); disc reads on the IOP
  side and their data (identical sectors, identical checksums of all 858 IOP->EE
  copies); EE file I/O (none); RPC calls and replies (sound and stream servers, apart
  from 4 more movie-chunk reads); threads, semaphores, event flags; VU1 programs
  uploaded/called (identical sets); leftover data in the freed movie buffers (zero/0xFF
  fills change nothing). What differs: the game's own logic takes another branch:
  only good runs call 0x19bf70 (from the intro event interpreter 0x19cb70, a command
  switch that advances a timer at +0x6F0C), only bad runs call 0x2eb5f0 (from
  0x2eb080). Next step: find what selects that case (the interpreter's command stream
  or a flag), e.g. WRITEWATCH on the switch variable, or save-state bisection of EE RAM.
- Movies are shown without game flips: the `[freeze]` watchdog now ignores time when a
  movie is playing (it reported false freezes during the reporter movie).

- 2026-11-26 night: VIF1/VU1 on a worker thread (intro at 100% of real speed), movie
  sound, steady menu music, the texture-cache override freeze fixed. Open: the
  heaviest intro stretch draws 17-22 frames/s: the VU1 work (~30 ms a frame, spread
  over many translated blocks, worker idle 35%) is the limit, not latency. Save states
  work in a running session (F5/F9). The test route no longer walks the player (the
  stick presses at 140 s+ have no effect now that the game runs at full speed: retime
  it, ideally by vsync).

- 2026-11-25 evening: gameplay at 100% with every game frame shown and no dropped
  sound; light glows fixed. Open: the intro camcorder cutscenes run at 81-96% (frames
  lost, short faded sound gaps there); the opening reporter cutscene has no sound
  (backlog); save states (backlog). Once per run, at the menu -> new game load, the IOP
  gets >200 ms ahead (RPC bursts through disc waits, lead forgiven past 50 ms) and
  ~1.3 s of menu music is dropped in one jump (`[perf] dropped=`): pay leads back or
  cap bursts while ahead.
- The heaviest intro stretch (~73%) is bound by VU1 work on the game thread (vif1 ~70% of
  real time). Next lever: run VIF1/VU1 on its own thread, overlapping the EE as on the PS2.

- 2026-11-25: the test route (intro, then gameplay) runs at 100% of real speed from
  the intro on. Still to check: other levels, heavier fights. Next levers if needed:
  the flip still waits for the GS (ordered display updates would let the CPU run one
  frame ahead), translated VU1 code (~36% of the game thread), the IOP interpreter.
- VU1 "budget hit" loops: the ones in cutscenes were the DMA chain cut (fixed
  2026-11-25); none left on the test route. Recheck level loading.
- VU0 macro VDIV/VSQRT/VRSQRT (section 3).

## 15. Windows and Linux builds (2026-12-18)

The project grew up on macOS, but upstream PS2Recomp is Windows-first (tested mainly
with MSVC; its CMake even fetches a prebuilt FFmpeg on Windows). What made our Mac
build Mac-only, and how it was found without a Windows or Linux machine:
- **Survey with greps over the patch's files**, not the whole engine: Unix and Apple
  headers (`dlfcn.h`, `mach-o/dyld.h` unguarded in the call profiler), POSIX calls
  (`localtime_r`), Apple APIs (QoS, Grand Central Dispatch: already guarded with a
  fallback), GCC/Clang extensions (`__builtin_ctz`, `__attribute__`; the generated VU1
  blocks use `always_inline` ~19,500 times, so **Windows builds with clang-cl**, not
  MSVC), `std::filesystem::path::c_str()` handed to C functions (wide on Windows: use
  `.string().c_str()`; with `%s` it even compiles and prints garbage).
- **OpenGL**: the redraw included `<OpenGL/gl3.h>`. raylib already loads GL with glad
  on every platform and its static library exports the `glad_gl*` pointers, so
  including raylib's `external/glad.h` works everywhere. Doing it on the Mac too means
  the Windows/Linux GL code is the code the Mac runs (window shots identical).
- **x86-64 checks on an Apple Silicon Mac** without a second build tree: replay the
  build's `compile_commands.json` with `-arch x86_64 -fsyntax-only`, dropping
  `-mcpu`, ThinLTO, the PGO profile and the ARM precompiled header (`-Xclang
  -include-pch`): engine, IOP, translator, VU1 blocks and generated game code all
  passed. A fresh CMake build folder re-downloads every FetchContent dependency:
  `FETCHCONTENT_FULLY_DISCONNECTED=ON` makes it fail instead of downloading.
- **Windows release builds have no console** (`/SUBSYSTEM:WINDOWS`): the launcher
  redirects the game's output into the session log (inherited handles work for GUI
  programs).
- **Shell scripts became Python** that runs everywhere: `tools/build.py` (the whole
  chain, steps skipped when done, its output kept in `recomp/build.log`; on Windows it
  takes Visual Studio's environment from `vcvars64.bat` via vswhere, as setuptools does,
  and looks programs up on that PATH, since Windows searches only the parent's),
  `tools/launch.py`, `tools/card.py`; `tools/run_boot.py` without a pseudo-terminal on
  Windows. Tested on the Mac, the launcher on a fake project folder (it rotates logs and
  copies cards: never test it on the player's own).
- **Git for Windows converts line endings**: `*.patch -text` in `.gitattributes`, and
  the engine is cloned with `core.autocrlf=false`, or `git apply` fails.
- **The function map is an input the repo did not have**: the translator reads
  `recomp/ghidra/manhunt_functions_fixed.csv` (Ghidra's function boundaries); without it
  a fresh checkout on any system translates differently. It was left out of git as
  "large and regenerable", but regenerating needs Ghidra and a JDK: it is in the repo
  since 2026-12-18 (the player agreed; addresses and generated names, no game code).
  Check what a fresh clone lacks before saying "anyone can build it".

### Everything from the player's own disc (2026-12-19)

The repo can't hold anything made from the game (code, textures), yet a fresh clone
should build the full game: speed and textures included. What made that work:
- **Generated code as a recipe of addresses.** The VU1 blocks (48 MB of C++ made from
  captured microcode) became `tools/vu1_recipe.txt`, 874 lines of offsets (see section 9).
  All 1,858 blocks come back exactly; `vu1_aot.py` writes a file only when its text
  changed, so running it on every build (1.6 s) recompiles nothing.
- **A C++ helper without libraries:** the texture decoder (`txd_textures.cpp`) used
  zlib for its PNGs, which Windows lacks. It now writes raw pixels (`<hash>.rgba`) and
  `textures.py` writes the PNGs with Python's own `zlib`: the 2,395 pictures came out
  byte-identical. On Windows it is built with clang-cl in Visual Studio's environment
  (`tools/vs_env.py`, shared with `build.py`).
- **Decisions about game content as hash lists:** the noise textures kept original
  and the signs whose words the AI upscaler changes were in the texture folder, with
  the recognized sign text as comments (game text). The repo has the hashes only
  (`tools/textures_keep.txt`, `tools/textures_plain.txt`); `upscale` gives the listed
  signs the plain sharpened upscale on every system (the text check that found them
  needs macOS's Vision). Test pipelines like this in a scratch texture folder
  (`PS2X_TEXTURE_DIR`) with a stand-in upscaler (`UPSCALER=` a script that resizes):
  the player's pack is never touched.
- **One opt-in step for the heavy part:** `tools/build.py --textures` (extract, then
  `upscale --only-new` if Upscayl is installed; 25 minutes on an M4). The upscaler's
  per-tile output goes to a file and a count of finished pictures is printed every
  30 s, so `recomp/build.log` stays readable.
