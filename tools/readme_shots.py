#!/usr/bin/env python3
"""Screenshots for README.md: the game as the app shows it (the window, at the
default 4x), from the scripted test routes of tools/regress.py.

    python3 tools/readme_shots.py capture [JOB ...]   play the routes, keep the window shots
    python3 tools/readme_shots.py compose             write docs/img/*.jpg from them

Shots land in recomp/readme_shots/JOB/ (not in git). Each run uses a fresh copy
of its route's memory card and the player's controls.txt settings, except what
the job changes; the scale is set to 4 (the default) so the pictures show what a
new player sees. Never while the player's game runs. The README keeps a few of
them, compressed, with no menus, subtitles or gore.
"""
import argparse
import glob
import importlib.util
import os
import re
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GAME = os.path.join(ROOT, 'recomp', 'game')
SHOTS = os.path.join(ROOT, 'recomp', 'readme_shots')
IMG = os.path.join(ROOT, 'docs', 'img')
PLAYER = os.path.join(ROOT, 'recomp', 'play', 'ps2EntryRunner')
RUNNER = os.path.join(ROOT, 'PS2Recomp', 'out', 'build', 'ps2xRuntime', 'ps2EntryRunner')

# Job: route, vsyncs to shoot, settings (env vars; pack=no turns the texture pack off).
# The same moment of one level in four ways, and the Mall for the opening picture.
JOBS = {
    'dereli': ('level-dereli', [3190], {}),
    'dereli-ps2': ('level-dereli', [3190], {'PS2X_HIRES': '1'}),
    'dereli-nopack': ('level-dereli', [3190], {'pack': 'no'}),
    'dereli-4by3': ('level-dereli', [3190], {'PS2X_MANHUNT_WIDESCREEN': '0'}),
    'mall': ('level-mall', [3670], {}),
}
# What docs/img gets: (job, shot) pairs, crop boxes in window pixels (2560x1440;
# the 4:3 window is 1920x1440) and labels.
HERO = ('mall', 3670)
PAIRS = {
    'resolution': [(('dereli-ps2', 3190), (900, 380, 1780, 1040), 'The PS2\'s own resolution'),
                   (('dereli', 3190), (900, 380, 1780, 1040), 'Redrawn at 4x')],
    'textures': [(('dereli-nopack', 3190), (0, 400, 880, 1000), 'The game\'s textures'),
                 (('dereli', 3190), (0, 400, 880, 1000), 'Upscaled texture pack')],
}
WIDESCREEN = [(('dereli-4by3', 3190), '4:3, as on the PS2'), (('dereli', 3190), '16:9 widescreen')]
GAP = 12


def load_regress():
    spec = importlib.util.spec_from_file_location('regress', os.path.join(ROOT, 'tools', 'regress.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def player_running():
    out = subprocess.run(['ps', '-axo', 'command'], capture_output=True, text=True).stdout.splitlines()
    return any(line == PLAYER or line.startswith(PLAYER + ' ') for line in out)


def capture(names):
    regress = load_regress()
    for name in names:
        route_name, vsyncs, settings = JOBS[name]
        route = regress.ROUTES[route_name]
        if player_running():
            raise SystemExit('The player\'s game is running: not capturing now.')
        out = os.path.join(SHOTS, name)
        shutil.rmtree(out, ignore_errors=True)
        os.makedirs(out)
        card = os.path.join(out, 'card')
        shutil.copytree(os.path.join(ROOT, 'recomp', 'cards', route['card']), card)
        keymap = os.path.join(ROOT, 'controls.txt')
        env = dict(os.environ, PS2X_RUNNER=RUNNER, PS2X_MC_ROOT=os.path.join(card, 'mc0'), PS2X_SHOTS='1',
                   PS2X_SHOT_EVERY='999999', PS2X_SHOT_VSYNC=','.join(str(v) for v in vsyncs), PS2X_SHOT_WINDOW='1',
                   PS2X_AUTOPRESS=route['presses'], PS2X_GPU_ONLY='0', PS2X_HIRES='4')
        env.update(route.get('env', {}))
        for key, value in settings.items():
            if key == 'pack':
                keymap = os.path.join(out, 'controls.txt')
                with open(os.path.join(ROOT, 'controls.txt')) as f:
                    text = f.read()
                with open(keymap, 'w') as f:
                    f.write(re.sub(r'(?m)^texture_pack\s*=\s*\w+', f'texture_pack = {value}', text))
            else:
                env[key] = value
        env['PS2X_KEYMAP'] = keymap
        for f in glob.glob(os.path.join(GAME, 'vsync_*.png')) + glob.glob(os.path.join(GAME, 'window_*.png')):
            os.remove(f)
        print(f'{name}: playing {route_name} ...', flush=True)
        subprocess.run([sys.executable, os.path.join(ROOT, 'tools', 'run_boot.py'), str(max(vsyncs) // 60 + 25),
                        os.path.join(out, 'run.log')], env=env, cwd=ROOT,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for f in glob.glob(os.path.join(GAME, 'vsync_*.png')) + glob.glob(os.path.join(GAME, 'window_*.png')):
            shutil.move(f, os.path.join(out, os.path.basename(f)))
        shutil.rmtree(card)
        print(f'  {sorted(f for f in os.listdir(out) if f.startswith("window_"))}', flush=True)


def shot(job, vsync):
    from PIL import Image
    path = os.path.join(SHOTS, job, f'window_{vsync}.png')
    if not os.path.exists(path):
        raise SystemExit(f'no {path}: run "capture {job}" first')
    return Image.open(path).convert('RGB')


def label(img, text):
    from PIL import Image, ImageDraw, ImageFont
    font = ImageFont.load_default(size=26)
    box = ImageDraw.Draw(img).textbbox((0, 0), text, font=font)
    w, h = box[2] - box[0] + 24, box[3] - box[1] + 18
    overlay = Image.new('RGBA', img.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    draw.rectangle((0, 0, w, h), fill=(0, 0, 0, 170))
    draw.text((12, 8 - box[1]), text, font=font, fill=(255, 255, 255, 255))
    return Image.alpha_composite(img.convert('RGBA'), overlay).convert('RGB')


def save(img, name):
    os.makedirs(IMG, exist_ok=True)
    path = os.path.join(IMG, name)
    img.save(path, quality=88, subsampling=0, optimize=True, progressive=True)
    print(f'{path}: {img.width}x{img.height}, {os.path.getsize(path) // 1024} KB')


def side_by_side(images):
    from PIL import Image
    out = Image.new('RGB', (sum(i.width for i in images) + GAP * (len(images) - 1), max(i.height for i in images)),
                    (255, 255, 255))
    x = 0
    for img in images:
        out.paste(img, (x, 0))
        x += img.width + GAP
    return out


def compose():
    from PIL import Image
    save(shot(*HERO).resize((1920, 1080), Image.LANCZOS), 'hero.jpg')
    for name, halves in PAIRS.items():
        save(side_by_side([label(shot(*src).crop(box), text) for src, box, text in halves]), f'{name}.jpg')
    # Both pictures at the same height, the pair as wide as the others.
    narrow, wide = (shot(*src) for src, _ in WIDESCREEN)
    width = 2 * 880 + GAP
    height = round((width - GAP) / (narrow.width / narrow.height + wide.width / wide.height))
    pictures = [label(img.resize((round(height * img.width / img.height), height), Image.LANCZOS), text)
                for img, (_, text) in zip((narrow, wide), WIDESCREEN)]
    save(side_by_side(pictures), 'widescreen.jpg')


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    sub = ap.add_subparsers(dest='cmd', required=True)
    c = sub.add_parser('capture')
    c.add_argument('jobs', nargs='*')
    sub.add_parser('compose')
    args = ap.parse_args()
    if args.cmd == 'capture':
        for name in args.jobs:
            if name not in JOBS:
                raise SystemExit(f'unknown job {name}; jobs: {", ".join(JOBS)}')
        capture(args.jobs or list(JOBS))
    else:
        compose()


if __name__ == '__main__':
    main()
