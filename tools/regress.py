#!/usr/bin/env python3
"""Regression screenshots: play fixed routes and compare the pictures.

Usage: python3 tools/regress.py run [ROUTE ...]   play the routes (all but scene-* by default;
                                                   NAME* picks by prefix, e.g. scene-*)
       python3 tools/regress.py update [ROUTE ...] make the latest shots the reference

Each route is a scripted run timed in game frames (vsyncs), so every run shows
the same game moments whatever the host speed, and starts from its own copy of
a memory card snapshot (recomp/cards/NAME, see tools/card.sh). "run" plays it once (muted,
with the test memory card), saves screenshots at fixed vsyncs in
recomp/regress/latest/ROUTE/, compares them with recomp/regress/reference/ROUTE/
and writes a sheet per route (reference | latest | difference) next to them.
It also summarises the log: lowest speed, sound gaps and drops, freezes, and
whether the game stopped reading the controller (a soft freeze).

Screenshots come from the game, so recomp/regress/ stays out of git.
"""
import os
import re
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GAME = os.path.join(ROOT, 'recomp', 'game')
BASE = os.path.join(ROOT, 'recomp', 'regress')

ROUTES = {
    # New game: skip the logo movie, Play, skip the reporter movie early (a
    # later skip has a known bug, see RECOMP_LEARNINGS.md), watch the title card
    # and the camcorder intro, then walk down the first alley.
    'intro': dict(seconds=135, card='scene2',
                  presses='v880:X,v1200:X,v1450:X,v4600:LU:300,v5000:LR:60,v5100:LU:300',
                  shots=[2100, 2500, 3300, 4500, 4700, 6200, 7500],
                  # Camcorder static differs in every run: allow more there.
                  loose={2100: 0.35, 2500: 0.35}),
    # The same new game with the reporter movie skipped 4-6 s in: the level load
    # behind the movie then outlasts 2^31 cycles of the performance counter the
    # game's clock reads (a black world until 2026-12-11; section 14).
    'intro-lateskip': dict(seconds=90, card='scene2', presses='v880:X,v1200:X,v1680:X',
                           shots=[2500, 3300, 4500], loose={2500: 0.35}),
    # Play from the player's saved checkpoint (main menu "Play"), then wander.
    'continue': dict(seconds=140, card='player-2026-11-26',
                     presses='v880:X,v1200:X'
                             ',v2000:LU:240,v2300:RR:60,v2400:LU:240,v2700:LL:90,v2800:LU:300'
                             ',v3200:RL:120,v3400:LU:360,v3900:LR:90,v4000:LU:360',
                     shots=[1700, 2200, 2600, 3000, 3600, 4200, 4800, 6000, 7500],
                     # From ~2600 the walk drifts between runs (camera-relative
                     # steering, timing): later shots are for looking at only.
                     loose={3000: 1.0, 3600: 1.0, 4200: 1.0, 4800: 1.0, 6000: 1.0, 7500: 1.0}),
    # Scene 2 from the player's end-of-scene-1 save: Load Game, Load Game, the
    # third slot ("Born Again", complete), the "Doorway Into Hell" title and
    # camcorder intro, then a walk through the first dark alleys.
    'scene2': dict(seconds=85, card='player-scene2',
                   presses='v880:X,v1150:D,v1180:D,v1220:X,v1350:X,v1450:D,v1480:D,v1540:X'
                           ',v2400:LU:400,v2850:RR:40,v2900:LU:400,v3350:RL:40,v3400:LU:500',
                   shots=[1500, 1800, 2000, 2300, 2600, 3000, 3300, 3700, 4000],
                   # The walk steers relative to the camera, so it drifts with frame
                   # timing after the first turn (v2850): on 2026-12-06 a GS-worker
                   # change sent it to another wall from ~3000 on, with the GPU
                   # picture of a loaded save state unchanged. Look at those only.
                   loose={2000: 0.35, 3000: 1.0, 3300: 1.0, 3700: 1.0, 4000: 1.0}),
}

# One route per level the player's saves reach (2026-12-11): Load Game, the card,
# the save's slot, then the level as it loads (the route is named after the level
# directory the log shows being read). A save is either at a scene's end (the next
# level starts) or mid-scene (it continues). The cards are fixed copies of the
# player's card backups (recomp/cards/tests-*; launch.sh keeps only the ten newest
# auto-* ones). Shots after ~40 s may show the failed-scene screen: the player
# stands still.
LEVEL_ROUTES = {
    'zoo': ('tests-20261207_110930', 0),
    'scrap2': ('tests-20261207_110930', 2),
    'dereli': ('tests-20261207_110930', 5),
    'zoo2': ('tests-20261207_191113', 0),
    'church': ('tests-20261208_145635', 0),
    'mall': ('tests-20261208_145635', 3),
    'pharm': ('tests-20261208_180026', 0),
    'asylum': ('tests-20261209_193910', 0),
    'cellbl': ('tests-20261209_193910', 3),
}


def load_slot_vsync(slot):
    """When load_slot_presses() confirms the slot (a shot just before shows the highlight)."""
    return 1600 + 60 * slot + 90


def load_slot_presses(slot):
    """Main menu: Load Game, Load Game (the card), down to save slot `slot`, load it.
    The list of saves shows up around vsync 1400 with seven saves on the card, and
    takes one down press per 60 vsyncs (30 apart, some were lost)."""
    downs = ''.join(f',v{1600 + 60 * i}:D' for i in range(slot))
    return f'v880:X,v1150:D,v1180:D,v1220:X,v1350:X{downs},v{load_slot_vsync(slot)}:X'


for _level, (_card, _slot) in LEVEL_ROUTES.items():
    _start = load_slot_vsync(_slot)
    # Movies stay on: skipping the logo movies brings the main menu up earlier, and
    # the first press then picked "Play" (the newest save) on every card.
    ROUTES[f'level-{_level}'] = dict(seconds=150, card=_card, presses=load_slot_presses(_slot),
                                     shots=[_start - 10] + list(range(_start + 300, 8701, 300)),
                                     loose={v: 1.0 for v in range(_start + 2700, 8701, 300)})

# Every story scene through the main menu's Select Scene, from a test card on
# which all 20 are unlocked (tools/card_unlock.py tests-20261209_193910
# tests-allscenes): scenes the player has not reached get tested too. Select Scene
# shows four scenes a page (two above, two below) and opens on the page of the
# last scene played (9-12 on this card); down goes to the page tabs, left and
# right switch pages, up enters the page on its bottom-left scene.
SELECT_CARD = 'tests-allscenes'


def select_scene_presses(scene):
    """(presses, vsync of the confirming press) for scene 1-20."""
    page, cell = divmod(scene - 1, 4)
    presses = ['v880:X', 'v1150:D', 'v1220:X', 'v1560:D']
    v = 1620
    for _ in range(abs(page - 2)):
        presses.append(f'v{v}:{"R" if page > 2 else "L"}')
        v += 60
    presses.append(f'v{v}:U')
    v += 60
    for key in {0: ['U'], 1: ['R', 'U'], 2: [], 3: ['R']}[cell]:
        presses.append(f'v{v}:{key}')
        v += 60
    presses.append(f'v{v + 30}:X')
    return ','.join(presses), v + 30


for _scene in range(1, 21):
    _presses, _start = select_scene_presses(_scene)
    # The shot just after the choice can land on the TV static between scenes
    # (random in every run): for looking at only, like the late ones.
    ROUTES[f'scene-{_scene:02d}'] = dict(seconds=150, card=SELECT_CARD, presses=_presses,
                                         shots=[_start - 10] + list(range(_start + 300, 8701, 300)),
                                         loose={_start + 300: 1.0, **{v: 1.0 for v in range(_start + 2700, 8701, 300)}})

# Shots are compared as 64x48 thumbnails (grain, scan lines and one-pixel
# shifts average out); an image counts as changed when over a tenth of the
# thumbnail differs by more than THUMB_LEVEL.
THUMB = (64, 48)
THUMB_LEVEL = 24
THUMB_SHARE = 0.10
CHANGED_LEVEL = 32       # the sheet marks pixels that differ by more than this in red


def run_route(name, route):
    latest = os.path.join(BASE, 'latest', name)
    os.makedirs(latest, exist_ok=True)
    for f in os.listdir(latest):
        if f.endswith('.png'):
            os.remove(os.path.join(latest, f))
    for f in os.listdir(GAME):
        if f.startswith('vsync_') and f.endswith('.png'):
            os.remove(os.path.join(GAME, f))
    log = os.path.join(latest, 'boot.log')
    env = dict(os.environ)
    # A fresh copy of the route's memory card snapshot (recomp/cards/NAME, made
    # with tools/card.sh): the menus depend on the saves, and saves the game
    # makes during the run must not change the snapshot.
    card = os.path.join(BASE, 'card', name)
    shutil.rmtree(card, ignore_errors=True)
    shutil.copytree(os.path.join(ROOT, 'recomp', 'cards', route['card']), card)
    env['PS2X_MC_ROOT'] = os.path.join(card, 'mc0')
    env.update({'PS2X_SHOTS': '1', 'PS2X_SHOT_EVERY': '999999',
                'PS2X_SHOT_VSYNC': ','.join(str(v) for v in route['shots']),
                'PS2X_AUTOPRESS': route['presses'], 'PS2X_PAD_TRACE': '1',
                # The shots are the PS2-sized picture: keep the CPU drawing it.
                'PS2X_GPU_ONLY': '0'})
    env.update(route.get('env', {}))
    for attempt in range(3):
        subprocess.run([sys.executable, os.path.join(ROOT, 'tools', 'run_boot.py'),
                        str(route['seconds']), log], env=env, check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        with open(log, errors='replace') as f:
            if sum(1 for line in f if line.startswith('[perf]')) > 5:
                break
        print(f'  {name}: the window did not open (attempt {attempt + 1}), retrying')
    for f in os.listdir(GAME):
        if f.startswith('vsync_') and f.endswith('.png'):
            shutil.move(os.path.join(GAME, f), os.path.join(latest, f))
    return latest, log


def player_running():
    """The play copy runs (matched by its executable, not by any command line
    that mentions it: pgrep -f also matched the shell that started this tool)."""
    play = os.path.join(ROOT, 'recomp', 'play', 'ps2EntryRunner')
    out = subprocess.run(['ps', '-axo', 'command'], capture_output=True, text=True).stdout
    return any(line.startswith(play) for line in out.splitlines())


def summarise(log):
    speeds, gaps, drops, freezes, pad_stops = [], 0, 0, 0, 0
    with open(log, errors='replace') as f:
        for line in f:
            if line.startswith('[perf]'):
                fields = dict(p.split('=', 1) for p in line.split() if '=' in p)
                try:
                    if float(fields.get('t', '0')) > 20:
                        speeds.append(float(fields['speed'].rstrip('%')))
                    gaps += int(fields.get('gaps', '0'))
                    drops += int(fields.get('spu2drop', '0ms').rstrip('ms') or 0)
                except (KeyError, ValueError):
                    pass
            elif line.startswith('[freeze] no game frame'):
                freezes += 1
            elif line.startswith('[pad] no pad read'):
                pad_stops += 1
    low = f'{min(speeds):.1f}%' if speeds else 'n/a'
    return (f'lowest speed {low}, sound gaps {gaps}, sound dropped {drops} ms, '
            f'freezes {freezes}, controller stopped being read {pad_stops}')


def compare(name, route, latest):
    from PIL import Image, ImageChops, ImageDraw
    reference = os.path.join(BASE, 'reference', name)
    rows, verdicts = [], []
    for vsync in route['shots']:
        shot = f'vsync_{vsync}.png'
        new_path, ref_path = os.path.join(latest, shot), os.path.join(reference, shot)
        new = Image.open(new_path).convert('RGB') if os.path.exists(new_path) else None
        ref = Image.open(ref_path).convert('RGB') if os.path.exists(ref_path) else None
        if new is None:
            verdicts.append(f'{vsync}: no shot (the run ended early?)')
        elif ref is None:
            verdicts.append(f'{vsync}: new (no reference yet)')
        else:
            if ref.size != new.size:
                ref = ref.resize(new.size)
            small_ref = ref.resize(THUMB, Image.BOX).convert('L')
            small_new = new.resize(THUMB, Image.BOX).convert('L')
            diff = ImageChops.difference(small_ref, small_new)
            values = list(diff.tobytes())  # one byte per pixel ('L')
            share = sum(1 for v in values if v > THUMB_LEVEL) / len(values)
            brightness = sum(small_new.tobytes()) / len(values)
            limit = route.get('loose', {}).get(vsync, THUMB_SHARE)
            verdicts.append(f'{vsync}: {"CHANGED" if share > limit else "same"} '
                            f'({100 * share:.0f}% of the picture differs; brightness {brightness:.0f})')
        rows.append((vsync, ref, new))
    # Sheet: one row per shot, reference | latest | differences in red.
    w, h = 320, 224
    sheet = Image.new('RGB', (3 * w, len(rows) * (h + 14)), (40, 40, 40))
    draw = ImageDraw.Draw(sheet)
    for i, (vsync, ref, new) in enumerate(rows):
        y = i * (h + 14)
        draw.text((4, y + 1), f'vsync {vsync}: reference | latest | differences', fill=(255, 255, 0))
        for j, img in enumerate((ref, new)):
            if img is not None:
                sheet.paste(img.resize((w, h)), (j * w, y + 14))
        if ref is not None and new is not None:
            mask = ImageChops.difference(ref.resize((w, h)), new.resize((w, h))).convert('L')
            mask = mask.point(lambda v: 255 if v > CHANGED_LEVEL else 0)
            red = Image.new('RGB', (w, h), (255, 0, 0))
            base = new.resize((w, h)).convert('L').convert('RGB')
            sheet.paste(Image.composite(red, base, mask), (2 * w, y + 14))
    path = os.path.join(BASE, 'latest', f'sheet_{name}.png')
    sheet.save(path)
    return verdicts, path


def main():
    args = sys.argv[1:]
    if not args or args[0] not in ('run', 'update'):
        raise SystemExit(__doc__)
    names = []
    for name in args[1:] or [n for n in ROUTES if not n.startswith('scene-')]:
        names += [n for n in ROUTES if n.startswith(name[:-1])] if name.endswith('*') else [name]
    for name in names:
        if name not in ROUTES:
            raise SystemExit(f'unknown route {name}; routes: {", ".join(ROUTES)}')
    if args[0] == 'update':
        for name in names:
            latest = os.path.join(BASE, 'latest', name)
            reference = os.path.join(BASE, 'reference', name)
            os.makedirs(reference, exist_ok=True)
            for f in os.listdir(reference):
                if f.endswith('.png'):
                    os.remove(os.path.join(reference, f))
            for f in os.listdir(latest):
                if f.endswith('.png'):
                    shutil.copy2(os.path.join(latest, f), os.path.join(reference, f))
            print(f'{name}: reference updated from the latest run')
        return
    if player_running():
        raise SystemExit('The game is being played; not running tests now.')
    for name in names:
        route = ROUTES[name]
        print(f'{name}: playing {route["seconds"]} s ...')
        latest, log = run_route(name, route)
        verdicts, sheet = compare(name, route, latest)
        print(f'{name}: {summarise(log)}')
        for line in verdicts:
            print(f'  {line}')
        print(f'  sheet: {os.path.relpath(sheet, ROOT)}')


if __name__ == '__main__':
    main()
