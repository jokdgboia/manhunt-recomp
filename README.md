# Manhunt (PS2) as a native Mac app

The PlayStation 2 version of Manhunt (NTSC-U, SLUS-20827), translated ahead of time
into C++ with [PS2Recomp](https://github.com/ran-j/ps2recomp) and built as a native
Apple Silicon app. Nothing is emulated instruction by instruction while you play:
the game's own code, and the microcode of its 3D vector unit, run as compiled Mac
code, and Mac code stands in for the PS2's graphics, sound and input/output chips.

![The Mall level running as a Mac app: 16:9 widescreen, redrawn at 4 times the PS2's resolution](docs/img/hero.jpg)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/pipeline-dark.svg">
  <img alt="How it works: your disc, PS2Recomp, clang, a native Mac app; inside it, Mac code stands in for the PS2's chips" src="docs/img/pipeline-light.svg">
</picture>

> **You need your own copy of the game.** This repository has the tools, the engine
> changes and the notes. It contains no game files, and none are downloaded:
> everything game-related is made on your Mac from your disc image.

## Where it stands

| | |
|---|---|
| **Story** | Played on the Mac from start to finish, all 20 scenes and the ending; scripted test runs cover every scene |
| **Speed** | A steady 30 frames per second (the game's own rate) on an M4 Mac mini, using about 1.1 to 1.3 CPU cores |
| **Picture** | Redrawn on the GPU at 2 to 6 times the PS2's resolution (smooth at all of them on an M4 Mac mini), true 16:9 widescreen |
| **Textures** | All 2,395 textures of the game upscaled 4 times, switchable while playing |
| **Sound and movies** | Music, effects, speech and every movie with its sound |
| **Mac app** | Double-click to play, keyboard or game controller (with vibration), fullscreen, four save-state slots |
| **Windows and Linux** | New: the same game builds there with one command (`tools/build.py`); first tests on a Windows PC are under way |

The full record (what was fixed, how, and what to reuse for the next game) is in
[RECOMP_LEARNINGS.md](RECOMP_LEARNINGS.md).

## Features

- **Native speed.** The game program becomes about 2,400 C++ files; the 3D vector
  unit's programs are rebuilt from the disc and translated too. The build is tuned with a
  profile of real play. Heavy scenes need about 1.5 times the PS2's own time for
  their 3D work, well inside a frame:

  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/img/speed-dark.svg">
    <img alt="3D work per game frame: opening cutscene 17.8 ms before, 11.8 now (PS2 7.7); scene 2 14.4 before, 10.2 now (PS2 6.7); Mall 23.6 before, 16.4 now (PS2 10.9); one frame at 30 fps is 33 ms" src="docs/img/speed-light.svg">
  </picture>

  | Test route | Before | Now | PS2 |
  |---|---|---|---|
  | Opening cutscene | 17.8 ms | 11.8 ms | 7.7 ms |
  | Scene 2, walking | 14.4 ms | 10.2 ms | 6.7 ms |
  | Mall, save state | 23.6 ms | 16.4 ms | 10.9 ms |

- **Sharp picture.** Every frame is redrawn on the GPU 2 to 6 times as sharp as the
  PS2's (4 by default), with the game's glows, blur and depth effects kept. **G**
  cycles soft, smooth and sharp scaling; **H** switches to the PS2's own resolution.
  On an M4 Mac mini even 6 stays smooth in the busiest rooms measured; on a 4K TV,
  5 looks almost the same as 6.

  ![The same moment at the PS2's own resolution and redrawn at 4 times: the blurred, jagged gate bars and shirt print come out sharp](docs/img/resolution.jpg)

- **True widescreen.** On by default through the game's own RATIO option: a third more
  to the sides, with the HUD, menus and text kept in shape and movies at 4:3.

  ![The same moment in 4:3, as on the PS2, and in 16:9: widescreen shows more on both sides and the HUD keeps its shape](docs/img/widescreen.jpg)

- **Sharper textures.** Every texture is read straight from the game's texture files,
  decoded exactly as the engine sees it, and upscaled 4 times. Signs whose words an
  AI upscaler would garble get a plain sharp upscale instead. **Y** switches between
  them and the originals; **T** switches smooth texture filtering (mipmaps and 16x
  anisotropic) on and off. A level's pictures are prepared during its loading screen,
  so its textures are sharp from the first frame.

  ![A brick wall with the game's own textures and with the upscaled texture pack: bricks and mortar come out sharper](docs/img/textures.jpg)

  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/img/textures-dark.svg">
    <img alt="Texture pack: collected while playing, 1,101 real textures and 2,344 copies of changing effects (46% of the game); read from the game's files, all 2,393, each once" src="docs/img/textures-light.svg">
  </picture>

- **Save states.** Four slots, kept between sessions, on top of the game's own saves:
  **F6** picks a slot and shows when it was saved, **F5** saves the exact moment in
  it, **F9** goes back to it. A state that does not fit the current build is refused
  and the game carries on.
- **A Mac app.** `Manhunt.app` starts the game without a Terminal window, backs up
  the memory card before every session and keeps a log of the last five sessions.
  Any key can be rebound in `controls.txt`; game controllers work through macOS's
  GameController framework, vibration included.

## What you need

On every system: **your Manhunt disc** (NTSC-U, SLUS-20827) as an ISO image and about
15 GB free. Optional: the **[Upscayl](https://upscayl.org)** app, for the sharper
textures.

**macOS:** a Mac with Apple Silicon (built and tested on an M4 Mac mini).
- **Xcode Command Line Tools:** `xcode-select --install`
- **[Homebrew](https://brew.sh)** packages: `brew install cmake pkg-config ffmpeg`
  (FFmpeg decodes the movies)
- **Python 3** with Pillow: `python3 -m pip install pillow`

**Windows** (10 or 11, 64-bit; any graphics card with OpenGL 3.3), in a terminal:
```
winget install -e --id Git.Git
winget install -e --id Python.Python.3.12
winget install -e --id Microsoft.VisualStudio.2022.BuildTools --override "--wait --passive --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended --add Microsoft.VisualStudio.Component.VC.Llvm.Clang --add Microsoft.VisualStudio.Component.VC.Llvm.ClangToolset --add Microsoft.VisualStudio.Component.VC.CMake.Project"
py -m pip install pillow
```
(The Build Tools bring Microsoft's linker, the Windows SDK, Clang, CMake and Ninja.
FFmpeg for the movies is downloaded by the engine's build.)

**Linux** (Debian/Ubuntu names; any graphics card with OpenGL 3.3):
```sh
sudo apt install git python3 python3-pil clang cmake ninja-build pkg-config \
  libavcodec-dev libavformat-dev libavutil-dev libswresample-dev libswscale-dev \
  libx11-dev libxrandr-dev libxinerama-dev libxcursor-dev libxi-dev libgl1-mesa-dev
```

## Build it on Windows or Linux

`tools/build.py` does all of it and skips what is done already: it gets the
engine, unpacks the disc, translates the game program and the 3D unit's programs,
builds the game and makes a starter. Everything it prints also goes to `recomp/build.log`. On Windows, use a
short folder such as `C:\manhunt` (the build's file names are long):

```
git clone https://github.com/jokdgboia/manhunt-recomp.git C:\manhunt
cd C:\manhunt
```
Copy your disc image into this folder as `Manhunt.iso`. Then, on Windows:
```
py tools\build.py
```
and double-click `Manhunt.bat` to play. On Linux (in the folder you cloned into):
```sh
python3 tools/build.py
python3 tools/launch.py
```
(`manhunt.desktop` in the folder starts it from the desktop menu once copied to
`~/.local/share/applications`.) The first build takes a while (about 2,400 files);
`python tools/build.py --check` shows what is there. Vibration works with XInput
controllers on Windows; not on Linux yet.

**Sharper textures (optional, any system):** install [Upscayl](https://upscayl.org)
(free; on Linux its `.deb`, or point `UPSCALER` at an `upscayl-bin`), then run the
build with `--textures` (`py tools\build.py --textures` on Windows). It takes every
texture out of your game's files and upscales them 4 times: about 25 minutes on an M4
Mac, 1.4 GB. **Y** switches them on and off while playing. The repository adds two
lists: noise textures kept as they are, and signs whose words the upscaler would
change, which get a plain sharpened upscale instead.

## Build it on a Mac

All commands run from the repository folder.

**1. Get the code and the engine.** The engine is upstream PS2Recomp plus this
project's changes, kept as one patch:

```sh
git clone https://github.com/jokdgboia/manhunt-recomp.git
cd manhunt-recomp
git clone https://github.com/ran-j/ps2recomp.git PS2Recomp
git -C PS2Recomp checkout e563698
git -C PS2Recomp apply ../patches/ps2recomp-manhunt.patch
```

**2. Unpack your disc.** Copy your disc image into the folder as `Manhunt.iso`, then:

```sh
python3 tools/iso9660.py Manhunt.iso extract-all recomp/game
python3 tools/iso9660.py Manhunt.iso extract /SLUS_208.27 extracted/ps2
```

**3. Translate the game program to C++** (with the function map:
`recomp/ghidra/manhunt_merged.toml` and `manhunt_functions_fixed.csv`):

```sh
cmake -S PS2Recomp -B PS2Recomp/out/build -DCMAKE_BUILD_TYPE=Release
cmake --build PS2Recomp/out/build --target ps2_recomp -j8
PS2Recomp/out/build/ps2xRecomp/ps2_recomp recomp/ghidra/manhunt_merged.toml > recomp/recomp.log
sh tools/sync_runner.sh
```

**4. Translate the 3D unit's programs to C++.** The repository holds only where they
are in the game program (`tools/vu1_recipe.txt`, no code); this rebuilds them from
your disc and translates them, in seconds:

```sh
python3 tools/vu1_aot.py --recipe PS2Recomp/ps2xRuntime/src/lib/vu/aot
```

(A program the game runs that the recipe does not list runs in the interpreter:
correct, only slower. `tools/vu1_recipe.py` says how to add one.)

**5. Build the game.** The first build takes 10 to 15 minutes; later ones only rebuild
what changed. On an M4, add `-DPS2X_TARGET_CPU=apple-m4` to the first command.

```sh
cmake -S PS2Recomp -B PS2Recomp/out/build -DCMAKE_BUILD_TYPE=Release
cmake --build PS2Recomp/out/build --target ps2EntryRunner -j8
```

**6. Make the app and play:**

```sh
bash tools/update_play_copy.sh
sh tools/make_app.sh
open Manhunt.app
```

(`python3 tools/build.py` does steps 1 to 5 and the play copy in one go on a Mac too.)

**7. Optional: sharper textures.** With the Upscayl app in `/Applications`, this reads
every texture from the game's files and upscales the ones without a picture yet
(about 25 minutes on an M4, 1.4 GB; `python3 tools/build.py --textures` does the same):

```sh
python3 tools/textures.py extract
python3 tools/textures.py upscale --only-new
```

`python3 tools/textures.py status` shows what is covered. A pack made another way
from `recomp/textures/files/` (another upscaler or model, or by hand) goes in with
`python3 tools/textures.py import FOLDER` as long as each picture keeps its texture's
name; its pictures take the place of those with the same names.

## Controls

Keyboard defaults (change them in `controls.txt`, made on the first start):

| PS2 | Keys | | PS2 | Keys |
|---|---|---|---|---|
| Left stick | W A S D | | Right stick | I J K L |
| ✕ | X, Space | | ○ | C, Esc |
| □ | Z | | △ | V |
| L1 / R1 | Q / E | | L2 / R2 | Left Shift / Right Shift |
| Start | Return | | Select | Tab |
| D-pad | Arrow keys | | | |

| Key | Does |
|---|---|
| F5 / F9 | Save the current moment / go back to it (in the current slot) |
| F6 | Pick the save-state slot (1 to 4) |
| G | Picture: soft (like a TV), smooth, sharp |
| H | Sharp picture or the PS2's own resolution |
| T | Smooth textures on or off |
| Y | Upscaled textures on or off |
| F11 or Cmd+F | Fullscreen |
| F1 | Engine debug panel |

## Checking changes

Scripted test runs drive the game with timed button presses from copies of real
memory cards, muted, and never touch your own card or saves:

- `python3 tools/regress.py run [ROUTE ...]` plays fixed routes (the opening, scene 2,
  and nine levels loaded from saves: `level-zoo`, `level-mall`, `level-asylum` and so
  on), saves screenshots at fixed game frames, compares them with the reference ones
  and reports speed, sound gaps and freezes.
- `python3 tools/perf.py run cutscene scene2 mall --label NAME` measures frame rate,
  3D time per frame against the PS2's, CPU and memory; `perf.py show` compares builds.
- `tools/card.sh save NAME` / `load NAME` keeps snapshots of the memory card
  (`python tools/card.py` on every system).

## Repository layout

| Path | What |
|---|---|
| `tools/` | The build (`build.py`), disc reading, test runs, the VU1 translator (`vu1_aot.py`, with `vu1_recipe.txt`: where the game's VU1 programs are in its program), the texture pipeline (`textures.py`, `txd_textures.cpp`, two hash lists), the app scripts, the dashboard data |
| `patches/ps2recomp-manhunt.patch` | Every engine change against upstream PS2Recomp `e563698` |
| `recomp/ghidra/*.toml` | The recompiler's configuration: function map and library stand-ins |
| `recomp/dashboard/` | Data behind the progress dashboard; `notes.json` is the task list and change log |
| `docs/img/` | The figures and screenshots above (`tools/readme_figures.py` draws the figures; `tools/readme_shots.py` takes the screenshots from the test routes) |
| `RECOMP_LEARNINGS.md` | How it was done, engine bugs found, and a checklist for the next game |

**Not in git:** the disc image and everything extracted or generated from it
(translated C++, the 3D unit's programs, textures, test screenshots, memory cards),
downloaded tools and logs. All of it is regenerated by the steps above.

## Credits

[PS2Recomp](https://github.com/ran-j/ps2recomp) (the recompiler and runtime this builds
on), [raylib](https://www.raylib.com) (window, input, sound),
[FFmpeg](https://ffmpeg.org) (movies), [Upscayl](https://upscayl.org) (texture
upscaling). Manhunt is a trademark of its owners; this project is not affiliated with
them and distributes none of the game's files.
