#!/usr/bin/env python3
"""Regression screenshots: play fixed routes and compare the pictures.

Usage: python3 tools/regress.py run [ROUTE ...]   play the routes (all by default)
       python3 tools/regress.py update [ROUTE ...] make the latest shots the reference

Each route is a scripted run timed in game frames (vsyncs), so every run shows
the same game moments whatever the host speed. "run" plays it once (muted,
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

INTRO = 'v880:X,v1040:X,v1200:X,v1360:X,v1520:X'
ROUTES = {
    # New game: title, menus, the opening cutscenes, then a walk down the
    # first alley (the player ends at the same spot in every run).
    'intro': dict(seconds=130,
                  presses=INTRO + ',v4400:LU:300,v4800:LR:60,v4900:LU:300',
                  shots=[2000, 2400, 3000, 4300, 4500, 6000, 7300]),
}

CHANGED_LEVEL = 32       # a pixel counts as changed past this difference (0-255)
CHANGED_SHARE = 0.005    # an image counts as changed past this share of pixels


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
    env.update({'PS2X_SHOTS': '1', 'PS2X_SHOT_EVERY': '999999',
                'PS2X_SHOT_VSYNC': ','.join(str(v) for v in route['shots']),
                'PS2X_AUTOPRESS': route['presses'], 'PS2X_PAD_TRACE': '1'})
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
            diff = ImageChops.difference(ref, new)
            gray = diff.convert('L').point(lambda v: 255 if v > CHANGED_LEVEL else 0)
            share = sum(1 for v in gray.getdata() if v) / (gray.width * gray.height)
            verdicts.append(f'{vsync}: {"CHANGED" if share > CHANGED_SHARE else "same"} '
                            f'({100 * share:.2f}% of pixels differ)')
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
    names = args[1:] or list(ROUTES)
    for name in names:
        if name not in ROUTES:
            raise SystemExit(f'unknown route {name}; routes: {", ".join(ROUTES)}')
    if args[0] == 'update':
        for name in names:
            latest = os.path.join(BASE, 'latest', name)
            reference = os.path.join(BASE, 'reference', name)
            os.makedirs(reference, exist_ok=True)
            for f in os.listdir(latest):
                if f.endswith('.png'):
                    shutil.copy2(os.path.join(latest, f), os.path.join(reference, f))
            print(f'{name}: reference updated from the latest run')
        return
    if subprocess.run(['pgrep', '-f', 'recomp/play/ps2EntryRunner'], stdout=subprocess.DEVNULL).returncode == 0:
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
