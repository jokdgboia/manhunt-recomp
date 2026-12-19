#!/usr/bin/env python3
"""Texture packs for the recompiled Manhunt: take every texture out of the game's
files, bring in higher-resolution versions, check the pipeline.

"extract" decodes every texture in the game's texture dictionaries (the .TXD files
in recomp/game) the way the engine sees them and saves each once to
recomp/textures/files/, named by the engine's hash of its pixels, with
files/index.csv saying which file and texture each comes from. Pictures in
recomp/textures/replace/ with the same name (the first 16 characters) are drawn
instead, at any size; Y switches the pack on and off while playing (and reads the
folder again). Nothing has to be played first: every level is covered at once.

    python3 tools/textures.py extract             every texture in the game's files -> files/
    python3 tools/textures.py status              what is extracted, dumped and replaced
    python3 tools/textures.py tidy                move pictures that match no texture in the
                                                  game's files (changing effects, screen
                                                  read-backs saved while playing) to stale/
    python3 tools/textures.py sheet [FILE.png]    contact sheet of the textures
    python3 tools/textures.py import FOLDER [--no-text-check]
                                                  copy upscaled pictures (an upscaler's
                                                  output folder, another pack) into
                                                  replace/, over those with the same
                                                  names; then the text check on them
    python3 tools/textures.py upscale [--scale N] [--model NAME] [--only-new] [--dumps]
                                                  run an installed upscaler on files/
                                                  (--dumps: also on textures only seen
                                                  in dump/) and import the results
    python3 tools/textures.py keep HASH [HASH...] # always draw these originals (removes their
                                                  pictures; upscale and import skip them)
    python3 tools/textures.py text                keep text readable: where an upscaled
                                                  picture changed the words of a sign, use a
                                                  plain sharpened upscale instead (also runs
                                                  by itself after "upscale", on the new ones)
    python3 tools/textures.py test-pack [--scale N] [--tint]
                                                  check the pipeline: plain resized
                                                  copies of every dump in replace/_test/
    python3 tools/textures.py remove-test-pack
    python3 tools/textures.py readme              write recomp/textures/README.txt

The game can also save each texture it draws with to recomp/textures/dump/
(controls.txt "dump_textures = yes"). With "extract" that is not needed: the only
textures the files do not hold are pictures the game changes while it runs (the
damage overlays, whose transparency changes every frame, and read-backs of the
screen), which are not worth a picture.

Needs Pillow (python3 -m pip show pillow); "extract" builds tools/txd_textures.cpp
with clang++ or g++ (macOS, Linux) or Visual Studio's clang-cl (Windows). The
texture folder is game content and stays out of git. PS2X_TEXTURE_DIR overrides the
folder (as for the game), PS2X_GAME_DIR the game's files (recomp/game).
"python tools/build.py --textures" runs extract and "upscale --only-new" for you.

Two lists come with the repository (hashes only): tools/textures_keep.txt, textures
always drawn as the original (noise: upscalers paint patterns into it), added to
the folder's keep_original.txt; and tools/textures_plain.txt, signs whose words the
AI upscaler changes, which "upscale" gives a plain sharpened upscale (on every
system; the text check that found them needs macOS).

"upscale" uses an upscaler that is already installed (it installs nothing): the
Real-ESRGAN command-line tool (realesrgan-ncnn-vulkan, on the PATH or in
third_party/realesrgan/) or the one inside the Upscayl app
(/Applications/Upscayl.app). UPSCALER=/path/to/binary picks another one with the
same options (-i -o -s -n -m -f).
"""
import concurrent.futures
import csv
import difflib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FOLDER = os.environ.get('PS2X_TEXTURE_DIR') or os.path.join(ROOT, 'recomp', 'textures')
DUMP = os.path.join(FOLDER, 'dump')
FILES = os.path.join(FOLDER, 'files')
STALE = os.path.join(FOLDER, 'stale')
GAME_DIR = os.environ.get('PS2X_GAME_DIR') or os.path.join(ROOT, 'recomp', 'game')
REPLACE = os.path.join(FOLDER, 'replace')
TEST = os.path.join(REPLACE, '_test')
KEEP = os.path.join(FOLDER, 'keep_original.txt')
TEXT_PLAIN = os.path.join(FOLDER, 'text_plain.txt')
REPO_KEEP = os.path.join(ROOT, 'tools', 'textures_keep.txt')
REPO_PLAIN = os.path.join(ROOT, 'tools', 'textures_plain.txt')
NAME = re.compile(r'^([0-9a-fA-F]{16})')
MAX_SIDE = 2048  # largest picture worth keeping (the game's 4x picture is 2048 wide)

README = """Texture pack folder for the recompiled Manhunt
==============================================

files/     Every texture in the game's files, one PNG each, taken out by
           "python3 tools/textures.py extract" (no playing needed). index.csv says
           which file and texture each comes from; a texture used in several levels
           is saved once.
dump/      Textures saved while playing with "dump_textures = yes" in controls.txt
           (not needed any more: files/ has them all).
stale/     Pictures moved out of replace/ by "tidy": they matched no texture in
           the game's files (saved from effects that change every frame).
replace/   Your higher-resolution versions. A picture here is drawn instead of the
           texture with the same name:
             - keep the first 16 characters of the name (the hash); anything after
               them is ignored, so "0123456789abcdef_x4.png" works too;
             - any size, same proportions (2x, 4x or 8x the original is typical);
             - PNG with transparency where the original has it (255 = opaque);
             - subfolders are fine (they are searched too).
           Y in the game switches the pack on and off and reads this folder again,
           so you can drop new pictures in while playing.

Making the pictures: upscale the files in files/ with any image upscaler (AI
upscalers do well on these photographic textures), into a folder of your choice,
then copy them over with

    python3 tools/textures.py import <that folder>

which matches the names, checks the proportions and reports what it took
(it also puts transparency back if the upscaler dropped it, and gives signs
whose words the upscaler changed a plain sharp upscale, see "text"). The same
brings in a pack made by someone else from these files. Pictures not named after
a texture of the game are left out: a pack made for an emulator (PCSX2) names
its pictures by that emulator's own hash. The new pictures take the place of
those in replace/ with the same names: to keep the pack you have, copy replace/
first. With an upscaler
installed (the Upscayl app, or Real-ESRGAN's command-line tool),

    python3 tools/textures.py upscale --only-new

does both steps for every texture that has no picture yet.
"python3 tools/textures.py status" shows what is covered.

keep_original.txt lists textures that are always drawn as the original (upscale and
import skip them): "python3 tools/textures.py keep <name>" adds one and removes its
picture. Use it for noise and similar effects: the TV static between scenes
(ff96343ec844c031) is random pixels, and upscalers paint patterns into it.

Notes: the pack is drawn in the sharp picture (controls.txt "resolution" 2-6, 4 by
default), not in the PS2's own picture (H, or resolution = 1). Textures with fine
see-through detail (fences, foliage, hair) need their
transparency upscaled cleanly; some textures are fonts and HUD pieces (upscale
those with a sharp, non-AI filter or leave them out). The name is a hash of the
decoded pixels: a texture that looks the same but differs in one pixel (another
palette, a variant) has its own name.
"""


def need_pillow():
    try:
        import PIL  # noqa: F401
    except ImportError:
        raise SystemExit('this needs Pillow (python3 -m pip install pillow); nothing was changed')


def pictures_in(folder):
    if not os.path.isdir(folder):
        return {}
    out = {}
    for f in os.listdir(folder):
        m = NAME.match(f)
        if m and f.lower().endswith('.png'):
            out[m.group(1).lower()] = os.path.join(folder, f)
    return out


def dumped():
    return pictures_in(DUMP)


def extracted():
    """The textures taken out of the game's files (files/), by hash."""
    return pictures_in(FILES)


def originals():
    """Every original texture known: the game's files first, then play dumps."""
    out = dumped()
    out.update(extracted())
    return out


def file_rows():
    """files/index.csv: one row per texture in a game file (hash, width, height,
    max_alpha, format, file, name); a hash used in several places has several rows."""
    path = os.path.join(FILES, 'index.csv')
    if not os.path.exists(path):
        return []
    with open(path) as f:
        return list(csv.DictReader(f))


def replaced():
    out = {}
    if not os.path.isdir(REPLACE):
        return out
    for base, _, files in os.walk(REPLACE):
        for f in files:
            m = NAME.match(f)
            if m and f.lower().endswith('.png'):
                out[m.group(1).lower()] = os.path.join(base, f)
    return out


def index_rows():
    path = os.path.join(DUMP, 'index.csv')
    if not os.path.exists(path):
        return {}
    rows = {}
    with open(path) as f:
        for row in csv.DictReader(f):
            rows[row['hash'].lower()] = row
    return rows


def hashes_in(path):
    """The texture names listed in a file (one per line; # starts a comment)."""
    out = set()
    if os.path.exists(path):
        with open(path) as f:
            for line in f:
                m = NAME.match(line.strip())
                if m:
                    out.add(m.group(1).lower())
    return out


def kept():
    """Hashes whose original texture is always drawn (keep_original.txt and the
    repository's tools/textures_keep.txt)."""
    return hashes_in(KEEP) | hashes_in(REPO_KEEP)


def repo_plain():
    """Signs whose words the AI upscaler changes (tools/textures_plain.txt)."""
    return hashes_in(REPO_PLAIN)


def size_of(path):
    from PIL import Image
    with Image.open(path) as im:
        return im.size


def cmd_status(_args):
    d, e, r = dumped(), extracted(), replaced()
    print(f'folder: {FOLDER}')
    rows = file_rows()
    if not e:
        print('files/: empty. "python3 tools/textures.py extract" takes every texture out of the game\'s files.')
    else:
        total = sum(os.path.getsize(p) for p in e.values())
        print(f'files/: {len(e)} textures ({len(rows)} in {len({row["file"] for row in rows})} game files, '
              f'the same one used in several places saved once), {total / 1e6:.1f} MB')
        sizes = {}
        for h, row in {row['hash']: row for row in rows}.items():
            key = f"{row['width']}x{row['height']}"
            sizes[key] = sizes.get(key, 0) + 1
        common = ', '.join(f'{k}: {v}' for k, v in sorted(sizes.items(), key=lambda kv: -kv[1])[:6])
        print(f'        sizes: {common}')
    if d:
        total = sum(os.path.getsize(p) for p in d.values())
        print(f'dump/: {len(d)} textures saved while playing, {total / 1e6:.1f} MB'
              + (f'; {len(set(d) - set(e))} of them are in no game file' if e else ''))
    test = {h for h, p in r.items() if os.sep + '_test' + os.sep in p}
    real = set(r) - test
    print(f'replace/: {len(real)} pictures' + (f' (+ {len(test)} test copies in replace/_test)' if test else ''))
    k, plain = kept(), text_plain()
    base = set(e) or set(d)
    if base:
        wanted = base - k
        covered = len(real & wanted)
        print(f'covered: {covered} of {len(wanted)} {"textures in the game files" if e else "dumped textures"} '
              f'({100 * covered / max(1, len(wanted)):.0f}%)' + (f'; {len(k)} kept as the original' if k else ''))
        if plain:
            print(f'{len(plain & real)} signs upscaled plainly so their text reads as drawn (text_plain.txt)')
    if e:
        stray = real - set(e)
        if stray:
            print(f'{len(stray)} pictures in replace/ match no texture in the game files '
                  '(effects that change every frame, screen read-backs): "tidy" moves them to stale/')
    stale = pictures_in(os.path.join(STALE, 'replace'))
    if stale:
        print(f'stale/: {len(stale)} pictures moved out of replace/ ("tidy"); delete the folder if you do not miss them')


def txd_tool():
    """tools/txd_textures.cpp, built with the engine's GS memory code (once, and again
    when either changes)."""
    source = os.path.join(ROOT, 'tools', 'txd_textures.cpp')
    engine = os.path.join(ROOT, 'PS2Recomp', 'ps2xRuntime')
    memory = os.path.join(engine, 'src', 'lib', 'gs', 'ps2_gs_memory.cpp')
    binary = os.path.join(FOLDER, '.bin', 'txd_textures' + ('.exe' if sys.platform == 'win32' else ''))
    include = os.path.join(engine, 'include')
    inputs = [source, memory, os.path.join(include, 'runtime', 'gs', 'ps2_gs_memory.h')]
    if not all(os.path.exists(p) for p in inputs):
        raise SystemExit('the engine sources (PS2Recomp/ps2xRuntime) are needed to decode textures exactly as it does')
    if not os.path.exists(binary) or os.path.getmtime(binary) < max(os.path.getmtime(p) for p in inputs):
        os.makedirs(os.path.dirname(binary), exist_ok=True)
        env = cwd = None
        if sys.platform == 'win32':
            import vs_env
            try:
                vs_path, env = vs_env.visual_studio()
                compiler = vs_env.clang_cl(vs_path)
            except vs_env.Missing as missing:
                raise SystemExit(f'the texture decoder is built with Visual Studio\'s clang-cl: {missing}')
            cmd = [compiler, '/nologo', '/std:c++20', '/O2', '/EHsc', '/w', '/I' + include, source, memory,
                   '/Fe' + binary]
            cwd = os.path.dirname(binary)  # where its .obj files go
        else:
            compiler = shutil.which('clang++') or shutil.which('g++') or shutil.which('c++')
            if not compiler:
                raise SystemExit('a C++ compiler (clang++ or g++) is needed to build the texture decoder')
            cmd = [compiler, '-std=c++20', '-O2', '-w', '-I', include, source, memory, '-o', binary]
        if subprocess.run(cmd, env=env, cwd=cwd).returncode != 0:
            raise SystemExit('tools/txd_textures.cpp did not build')
    return binary


def write_png(path, width, height, pixels):
    """An 8-bit RGBA PNG from width * height * 4 bytes (Python's own zlib)."""
    import struct
    import zlib
    stride = width * 4
    rows = b''.join(b'\0' + pixels[y * stride:(y + 1) * stride] for y in range(height))

    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xFFFFFFFF)
    png = (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 6, 0, 0, 0))
           + chunk(b'IDAT', zlib.compress(rows, 6)) + chunk(b'IEND', b''))
    with open(path + '.tmp', 'wb') as f:
        f.write(png)
    os.replace(path + '.tmp', path)


def cmd_extract(_args):
    """Every texture in the game's .TXD files -> files/<hash>.png and files/index.csv."""
    tool = txd_tool()
    txds = []
    for base, _, names in os.walk(GAME_DIR):
        txds += [os.path.join(base, n) for n in names if n.lower().endswith('.txd')]
    if not txds:
        raise SystemExit(f'no texture files (.TXD) in {GAME_DIR}: extract the game\'s files first')
    txds.sort()
    os.makedirs(FILES, exist_ok=True)
    result = subprocess.run([tool, FILES, GAME_DIR] + txds, capture_output=True, text=True)
    if result.returncode != 0:
        raise SystemExit(result.stderr.strip() or 'the texture decoder failed')
    formats = {'0': 'CT32', '19': 'T8', '20': 'T4'}
    rows, problems = [], []
    for line in result.stdout.splitlines():
        h, w, hh, psm, alpha, file, name, note = (line.split('\t') + [''] * 8)[:8]
        if h == '-':
            problems.append(f'  {file} {name}: {note}')
            continue
        rows.append({'hash': h, 'width': w, 'height': hh, 'max_alpha': alpha, 'format': formats.get(psm, psm),
                     'file': file, 'name': name})
    # The decoder wrote the new pictures' pixels (<hash>.rgba): PNGs from them.
    sizes = {row['hash']: (int(row['width']), int(row['height'])) for row in rows}

    def to_png(h):
        raw_path = os.path.join(FILES, h + '.rgba')
        with open(raw_path, 'rb') as f:
            pixels = f.read()
        w, hh = sizes.get(h, (0, 0))
        if w and len(pixels) == w * hh * 4:
            write_png(os.path.join(FILES, h + '.png'), w, hh, pixels)
        os.remove(raw_path)
    pending = [n[:-5] for n in os.listdir(FILES) if n.endswith('.rgba')]
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        list(pool.map(to_png, pending))
    with open(os.path.join(FILES, 'index.csv'), 'w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=['hash', 'width', 'height', 'max_alpha', 'format', 'file', 'name'])
        writer.writeheader()
        writer.writerows(rows)
    # Pictures left from an earlier run that no game file produces now.
    wanted = {row['hash'] for row in rows}
    removed = 0
    for h, p in extracted().items():
        if h not in wanted:
            os.remove(p)
            removed += 1
    r = replaced()
    print(f'{len(rows)} textures in {len(txds)} game files: {len(wanted)} different pictures in {FILES}'
          + (f' ({removed} old ones removed)' if removed else ''))
    print(f'{len(wanted & set(r))} have an upscaled picture already, {len(wanted - set(r) - kept())} have none yet '
          '("upscale --only-new" makes them)')
    if problems:
        print(f'{len(problems)} not decoded:')
        print('\n'.join(problems[:20]))


def cmd_tidy(_args):
    """Move replace/ pictures that match no texture in the game's files to stale/."""
    e = extracted()
    if not e:
        raise SystemExit('files/ is empty: run "extract" first (tidy compares replace/ with it)')
    dest = os.path.join(STALE, 'replace')
    moved = 0
    for h, p in replaced().items():
        if h in e or os.sep + '_test' + os.sep in p:
            continue
        os.makedirs(dest, exist_ok=True)
        shutil.move(p, os.path.join(dest, os.path.basename(p)))
        moved += 1
    if moved:
        print(f'{moved} pictures matched no texture in the game files; moved to {dest}')
        print('(put them back into replace/ to undo; delete the folder to free the space)')
    else:
        print('every picture in replace/ matches a texture in the game files')


def cmd_sheet(args):
    need_pillow()
    from PIL import Image, ImageDraw
    d = originals()
    if not d:
        raise SystemExit('no textures: run "python3 tools/textures.py extract" first')
    out = args[0] if args else os.path.join(FOLDER, 'sheet.png')
    cell, cols = 140, 12
    names = sorted(d)
    sheet = Image.new('RGB', (cols * cell, ((len(names) + cols - 1) // cols) * (cell + 14)), (30, 30, 30))
    draw = ImageDraw.Draw(sheet)
    for i, h in enumerate(names):
        with Image.open(d[h]) as im:
            im = im.convert('RGBA')
            bg = Image.new('RGBA', im.size, (110, 110, 110, 255))
            bg.alpha_composite(im)
            thumb = bg.convert('RGB')
            thumb.thumbnail((cell - 6, cell - 6))
        x, y = (i % cols) * cell, (i // cols) * (cell + 14)
        sheet.paste(thumb, (x + 3, y + 3))
        draw.text((x + 3, y + cell - 2), h[:10], fill=(200, 200, 200))
    sheet.save(out)
    print(f'{len(names)} textures -> {out}')


def import_folder(src):
    """Copy the pictures in src (subfolders too) into replace/ as PNG: those whose
    names start with the name of one of the game's textures. Returns the names taken."""
    need_pillow()
    from PIL import Image
    if not os.path.isdir(src):
        raise SystemExit(f'{src}: no such folder')
    d = originals()
    os.makedirs(REPLACE, exist_ok=True)
    took, unknown = [], []
    skipped = fixed = 0
    keep = kept()
    for base, _, files in os.walk(src):
        for f in sorted(files):
            if not f.lower().endswith(('.png', '.webp', '.tif', '.tiff', '.jpg', '.jpeg')):
                continue
            m = NAME.match(f)
            if not m or (d and m.group(1).lower() not in d):
                # Not one of the game's textures: a pack for another program (an
                # emulator names its pictures by its own hash) could never be drawn.
                unknown.append(f)
                continue
            h = m.group(1).lower()
            if h in keep:
                skipped += 1
                continue
            path = os.path.join(base, f)
            with Image.open(path) as im:
                w, hh = im.size
                if h in d:
                    ow, oh = size_of(d[h])
                    if abs(w / ow - hh / oh) > 0.02 * max(w / ow, hh / oh):
                        print(f'  {f}: {w}x{hh} has other proportions than the texture ({ow}x{oh}); skipped')
                        skipped += 1
                        continue
                    if w < ow or hh < oh:
                        print(f'  {f}: smaller than the texture ({ow}x{oh}); skipped')
                        skipped += 1
                        continue
                out = os.path.join(REPLACE, h + '.png')
                im = im.convert('RGBA')
                if max(im.size) > MAX_SIDE:
                    # The 4x picture is 2048 pixels wide: bigger only costs memory and loading time.
                    f2 = MAX_SIDE / max(im.size)
                    im = im.resize((max(1, round(im.width * f2)), max(1, round(im.height * f2))), Image.LANCZOS)
                if h in d:
                    # Some upscalers drop transparency: take it from the original then.
                    with Image.open(d[h]) as orig:
                        oa = orig.convert('RGBA').getchannel('A')
                    if oa.getextrema()[0] < 255 and im.getchannel('A').getextrema()[0] == 255:
                        im.putalpha(oa.resize(im.size, Image.LANCZOS))
                        fixed += 1
                im.save(out)
                took.append(h)
    if unknown:
        print(f'{len(unknown)} pictures left out: their names are not the names of the game\'s textures '
              f'(e.g. {", ".join(unknown[:3])})')
        print('  The names have to start with a texture\'s name from recomp/textures/files/ (16 characters).'
              '\n  A pack made for an emulator (PCSX2) names its pictures by that emulator\'s own hash.')
    if not took:
        print(f'Nothing was copied into {REPLACE}.')
        return took
    if not d:
        print('files/ is empty, so the names could not be checked: '
              '"python3 tools/textures.py extract" takes the textures out of the game\'s files.')
    # Signs given a plain upscale earlier (text_plain.txt) now have the new pack's
    # picture: off the list, so the text check looks at them again.
    plain = text_plain() & set(took)
    if plain:
        lines = [l for l in open(TEXT_PLAIN).read().splitlines()
                 if l.startswith('#') or not l.strip() or l.split()[0].lower() not in plain]
        open(TEXT_PLAIN, 'w').write('\n'.join(lines) + '\n')
    print(f'{len(took)} pictures copied into {REPLACE}' + (f', {skipped} skipped' if skipped else '') +
          (f'; transparency taken from the original for {fixed}' if fixed else ''))
    print('In the game, press Y twice (off, on) to read the folder again, or restart it.')
    return took


def cmd_import(args):
    folders = [a for a in args if not a.startswith('--')]
    if len(folders) != 1:
        raise SystemExit('usage: textures.py import FOLDER [--no-text-check]')
    took = import_folder(folders[0])
    # Signs: AI upscalers invent letters in small text. --no-text-check takes the
    # pack's pictures as they are (a pack whose signs were drawn by hand).
    if took and '--no-text-check' not in args:
        check_text(sorted(took))


def find_upscaler():
    """(binary, models folder or None) of an installed Real-ESRGAN-style upscaler."""
    candidates = []
    if os.environ.get('UPSCALER'):
        candidates.append(os.environ['UPSCALER'])
    on_path = shutil.which('realesrgan-ncnn-vulkan')
    if on_path:
        candidates.append(on_path)
    candidates += [os.path.join(ROOT, 'third_party', 'realesrgan', 'realesrgan-ncnn-vulkan'),
                   '/Applications/Upscayl.app/Contents/Resources/bin/upscayl-bin',  # macOS
                   '/opt/Upscayl/resources/bin/upscayl-bin',                      # Linux (.deb)
                   '/usr/lib/upscayl/resources/bin/upscayl-bin']
    if sys.platform == 'win32':
        for base in (os.environ.get('ProgramFiles', r'C:\Program Files'),
                     os.path.join(os.environ.get('LOCALAPPDATA', ''), 'Programs')):
            candidates.append(os.path.join(base, 'Upscayl', 'resources', 'bin', 'upscayl-bin.exe'))
    for binary in candidates:
        if binary and os.path.isfile(binary) and os.access(binary, os.X_OK):
            here = os.path.dirname(binary)
            for models in (os.path.join(here, 'models'), os.path.join(os.path.dirname(here), 'models')):
                if os.path.isdir(models):
                    return binary, models
            return binary, None
    return None, None


def cmd_upscale(args):
    import subprocess
    import tempfile
    scale = int(args[args.index('--scale') + 1]) if '--scale' in args else 4
    binary, models = find_upscaler()
    if not binary:
        raise SystemExit('No upscaler found (realesrgan-ncnn-vulkan, or the Upscayl app). Nothing was changed.\n'
                         'Install one first, or upscale dump/ with any tool you like and run:\n'
                         '    python3 tools/textures.py import <its output folder>')
    model = args[args.index('--model') + 1] if '--model' in args else None
    if not model and models:
        names = sorted({f.rsplit('.', 1)[0] for f in os.listdir(models) if f.endswith('.param')})
        # Compared on Manhunt's textures: ultramix-balanced keeps the grit sharp without
        # inventing cracks (remacri) or flattening (digital-art); ultrasharp is close.
        for preferred in ('ultramix-balanced-4x', 'ultrasharp-4x', 'realesrgan-x4plus', 'realesrgan-x4fast'):
            if preferred in names:
                model = preferred
                break
        model = model or (names[0] if names else None)
    d = extracted()
    if '--dumps' in args:
        d = {**dumped(), **d}
    if not d:
        raise SystemExit('files/ is empty: run "python3 tools/textures.py extract" first')
    signs = text_plain() | repo_plain()
    todo = {h: p for h, p in d.items() if h not in kept() and h not in signs}
    if '--only-new' in args:
        have = replaced()
        todo = {h: p for h, p in todo.items() if h not in have}
    plain_signs(d, scale)
    if not todo:
        print('every texture has a picture already')
        return
    with tempfile.TemporaryDirectory(prefix='mh_textures_') as work:
        src, out = os.path.join(work, 'in'), os.path.join(work, 'out')
        os.makedirs(src)
        os.makedirs(out)
        for h, p in todo.items():
            shutil.copy2(p, os.path.join(src, h + '.png'))  # upscayl-bin skips symbolic links
        cmd = [binary, '-i', src, '-o', out, '-s', str(scale), '-f', 'png']
        if models:
            cmd += ['-m', models]
        if model:
            cmd += ['-n', model]
        print(f'upscaling {len(todo)} textures {scale}x with {os.path.basename(binary)}' + (f' ({model})' if model else ''),
              flush=True)
        # Its output (a line per tile) goes to a file; the count of finished pictures here.
        log_path = os.path.join(work, 'upscaler.log')
        with open(log_path, 'w') as log:
            proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT)
            shown = time.monotonic()
            while proc.poll() is None:
                time.sleep(1)
                if time.monotonic() - shown >= 30:
                    print(f'  {len(os.listdir(out))} of {len(todo)} done', flush=True)
                    shown = time.monotonic()
        if proc.returncode != 0:
            with open(log_path, errors='replace') as log:
                print(log.read()[-3000:])
            raise SystemExit(f'the upscaler stopped with code {proc.returncode}; nothing was imported')
        import_folder(out)
    # Signs: the upscaler invents letters in small text. Check what was just made.
    check_text(sorted(todo))


def plain_signs(d, scale):
    """Signs the AI upscaler gets wrong (tools/textures_plain.txt) and have no picture
    yet: a plain sharpened upscale, listed in the folder's text_plain.txt."""
    need_pillow()
    have = replaced()
    new = sorted(h for h in repo_plain() if h in d and h not in have and h not in kept())
    if not new:
        return
    os.makedirs(REPLACE, exist_ok=True)
    for h in new:
        plain_upscale(d[h], os.path.join(REPLACE, h + '.png'), scale)
    lines = open(TEXT_PLAIN).read().splitlines() if os.path.exists(TEXT_PLAIN) else [
        '# Textures with text whose picture is a plain sharpened upscale (tools/textures.py text):',
        '# the upscaler changed their words. upscale leaves them as they are.']
    lines += [f'{h}  # from tools/textures_plain.txt' for h in new]
    open(TEXT_PLAIN, 'w').write('\n'.join(lines) + '\n')
    print(f'{len(new)} signs upscaled plainly so their text reads as drawn (tools/textures_plain.txt)')


def cmd_keep(args):
    if not args:
        raise SystemExit('usage: textures.py keep HASH [HASH...]  (the first characters of the name are enough)')
    d, r, k = originals(), replaced(), kept()
    lines = open(KEEP).read().splitlines() if os.path.exists(KEEP) else [
        '# Textures drawn as the original even when replace/ has a picture for them',
        '# (one name per line; tools/textures.py upscale and import skip them).']
    for prefix in args:
        prefix = prefix.lower()
        matches = [h for h in d if h.startswith(prefix)] or ([prefix] if NAME.match(prefix) else [])
        if len(matches) != 1:
            print(f'{prefix}: {"no" if not matches else "several"} textures match; give more characters')
            continue
        h = matches[0]
        if h not in k:
            lines.append(h)
            k.add(h)
        if h in r:
            os.remove(r[h])
            print(f'{h}: picture removed; the original is drawn')
        else:
            print(f'{h}: kept as the original')
    os.makedirs(FOLDER, exist_ok=True)
    with open(KEEP, 'w') as f:
        f.write('\n'.join(lines) + '\n')
    print('In the game, press Y twice (off, on) to read the folder again, or restart it.')


def cmd_test_pack(args):
    need_pillow()
    from PIL import Image
    scale = 4
    tint = '--tint' in args
    if '--scale' in args:
        scale = int(args[args.index('--scale') + 1])
    d = originals()
    if not d:
        raise SystemExit('no textures: run "python3 tools/textures.py extract" first')
    os.makedirs(TEST, exist_ok=True)
    for h, path in d.items():
        with Image.open(path) as im:
            im = im.convert('RGBA')
            # Premultiplied, so see-through texels don't bleed their colour in.
            big = im.convert('RGBa').resize((im.width * scale, im.height * scale), Image.LANCZOS).convert('RGBA')
            if tint:
                r, g, b, a = big.split()
                r = r.point(lambda v: v * 6 // 10)
                b = b.point(lambda v: v * 6 // 10)
                big = Image.merge('RGBA', (r, g, b, a))
            big.save(os.path.join(TEST, f'{h}_test.png'))
    print(f'{len(d)} test pictures ({scale}x{", green tint" if tint else ""}) in {TEST}')
    print('Remove them with: python3 tools/textures.py remove-test-pack')


def cmd_remove_test_pack(_args):
    if os.path.isdir(TEST):
        n = len(os.listdir(TEST))
        shutil.rmtree(TEST)
        print(f'removed {n} test pictures ({TEST})')
    else:
        print('no test pictures')


def cmd_readme(_args):
    os.makedirs(REPLACE, exist_ok=True)
    with open(os.path.join(FOLDER, 'README.txt'), 'w') as f:
        f.write(README)
    print(f'wrote {os.path.join(FOLDER, "README.txt")}')


def text_plain():
    """Textures whose picture is a plain sharpened upscale, to keep their text readable."""
    if not os.path.exists(TEXT_PLAIN):
        return set()
    return {l.split()[0].lower() for l in open(TEXT_PLAIN) if l.strip() and not l.startswith('#')}


def ocr_tool():
    """macOS's own text recognition (Vision) through tools/ocr_text.swift, built once."""
    if sys.platform != 'darwin':
        print('text check skipped: it uses macOS\'s text recognition (the signs known to need it are in '
              'tools/textures_plain.txt)')
        return None
    source = os.path.join(ROOT, 'tools', 'ocr_text.swift')
    binary = os.path.join(FOLDER, '.bin', 'ocr_text')
    if not os.path.exists(binary) or os.path.getmtime(binary) < os.path.getmtime(source):
        if not shutil.which('swiftc'):
            print('text check skipped: swiftc (Xcode command line tools) is not available')
            return None
        os.makedirs(os.path.dirname(binary), exist_ok=True)
        if subprocess.run(['swiftc', '-O', '-o', binary, source]).returncode != 0:
            print('text check skipped: tools/ocr_text.swift did not build')
            return None
    return binary


def read_texts(tool, paths):
    """{path: (confidence, text)} for pictures, read 8 at a time."""
    result = {}
    chunks = [paths[i::8] for i in range(8)]
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        for out in pool.map(lambda c: subprocess.run([tool] + c, capture_output=True, text=True).stdout if c else '', chunks):
            for line in out.splitlines():
                parts = line.split('\t')
                if len(parts) == 3:
                    result[parts[0]] = (float(parts[1]), parts[2])
    return result


def plain_upscale(src, dst, scale=4):
    """Lanczos and a light sharpening: the original's letters, larger (alpha kept)."""
    from PIL import Image, ImageFilter
    with Image.open(src) as im:
        im = im.convert('RGBA')
        size = (im.width * scale, im.height * scale)
        if max(size) > MAX_SIDE:
            f = MAX_SIDE / max(size)
            size = (max(1, round(size[0] * f)), max(1, round(size[1] * f)))
        big = im.convert('RGBa').resize(size, Image.LANCZOS).convert('RGBA')
        rgb = big.convert('RGB').filter(ImageFilter.UnsharpMask(radius=2, percent=80, threshold=2))
        rgb.putalpha(big.getchannel('A'))
        rgb.save(dst)


def check_text(hashes):
    """Where an upscaled sign reads differently from the original, use the plain upscale.

    A texture has text if the original and its plain upscale read alike (patterns
    that only look like letters to the recognizer read differently each time). Its
    upscaled picture is replaced when the plain one reads clearly closer to the
    original than it does (both readings are noisy: no switch on a tie)."""
    need_pillow()
    tool = ocr_tool()
    if not tool:
        return
    d, r, k, plain = originals(), replaced(), kept(), text_plain()
    hashes = [h for h in hashes if h in d and h in r and h not in k and h not in plain]
    if not hashes:
        return
    norm = lambda t: re.sub(r'[^A-Z0-9]', '', t.upper())
    sim = lambda a, b: difflib.SequenceMatcher(None, norm(a), norm(b)).ratio()
    print(f'reading the text in {len(hashes)} textures (macOS text recognition)...')
    first = read_texts(tool, [d[h] for h in hashes] + [r[h] for h in hashes])
    signs = [h for h in hashes if first.get(d[h], (0, ''))[0] >= 0.5 and len(norm(first.get(d[h], (0, ''))[1])) >= 3]
    switched = []
    with tempfile.TemporaryDirectory(prefix='mh_text_') as work:
        plains = {h: os.path.join(work, h + '.png') for h in signs}
        for h in signs:
            plain_upscale(d[h], plains[h])
        second = read_texts(tool, list(plains.values()))
        for h in signs:
            original = first[d[h]][1]
            upscaled = first.get(r[h], (0, ''))[1]
            plainly = second.get(plains[h], (0, ''))[1]
            if len(norm(plainly)) < 3 or sim(original, plainly) < 0.6:
                continue  # not stable text: a pattern the recognizer reads as letters
            if sim(plainly, original) >= sim(upscaled, original) + 0.15:
                shutil.copy2(plains[h], os.path.join(REPLACE, h + '.png'))
                switched.append((h, original))
    if switched:
        lines = open(TEXT_PLAIN).read().splitlines() if os.path.exists(TEXT_PLAIN) else [
            '# Textures with text whose picture is a plain sharpened upscale (tools/textures.py text):',
            '# the upscaler changed their words. upscale leaves them as they are.']
        lines += [f'{h}  # {text[:60]}' for h, text in switched]
        open(TEXT_PLAIN, 'w').write('\n'.join(lines) + '\n')
    print(f'{len(signs)} textures with text; {len(switched)} upscaled again plainly so their text reads as drawn'
          + (' (listed in text_plain.txt)' if switched else ''))


def cmd_text(_args):
    d, r = originals(), replaced()
    check_text(sorted(h for h in d if h in r))


COMMANDS = {
    'status': cmd_status, 'extract': cmd_extract, 'tidy': cmd_tidy, 'sheet': cmd_sheet, 'import': cmd_import, 'upscale': cmd_upscale, 'test-pack': cmd_test_pack,
    'remove-test-pack': cmd_remove_test_pack, 'readme': cmd_readme, 'keep': cmd_keep, 'text': cmd_text,
}

if __name__ == '__main__':
    if len(sys.argv) < 2 or sys.argv[1] not in COMMANDS:
        print(__doc__)
        sys.exit(1)
    COMMANDS[sys.argv[1]](sys.argv[2:])
