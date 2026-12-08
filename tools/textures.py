#!/usr/bin/env python3
"""Texture packs for the recompiled Manhunt: browse the game's textures, bring in
higher-resolution versions, check the pipeline.

The game saves each texture it draws with to recomp/textures/dump/ when
controls.txt says "dump_textures = yes" (play normally; every place you visit adds
its textures). Pictures in recomp/textures/replace/ with the same name (the first 16
characters, a hash of the texture's pixels) are drawn instead, at any size; Y
switches the pack on and off while playing (and reads the folder again).

    python3 tools/textures.py status              what is dumped and replaced
    python3 tools/textures.py sheet [FILE.png]    contact sheet of the dumped textures
    python3 tools/textures.py import FOLDER       copy upscaled pictures (from an
                                                  upscaler's output folder) into replace/
    python3 tools/textures.py upscale [--scale N] [--model NAME] [--only-new]
                                                  run an installed upscaler on dump/
                                                  and import the results (see below)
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

Needs Pillow (python3 -m pip show pillow). The texture folder is game content and
stays out of git. PS2X_TEXTURE_DIR overrides the folder (as for the game).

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

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FOLDER = os.environ.get('PS2X_TEXTURE_DIR') or os.path.join(ROOT, 'recomp', 'textures')
DUMP = os.path.join(FOLDER, 'dump')
REPLACE = os.path.join(FOLDER, 'replace')
TEST = os.path.join(REPLACE, '_test')
KEEP = os.path.join(FOLDER, 'keep_original.txt')
TEXT_PLAIN = os.path.join(FOLDER, 'text_plain.txt')
NAME = re.compile(r'^([0-9a-fA-F]{16})')
MAX_SIDE = 2048  # largest picture worth keeping (the game's 4x picture is 2048 wide)

README = """Texture pack folder for the recompiled Manhunt
==============================================

dump/      The game's textures, one PNG per texture (and per palette), saved while
           playing with "dump_textures = yes" in controls.txt. index.csv lists their
           sizes. Play through the places you want covered; nothing is saved twice.
replace/   Your higher-resolution versions. A picture here is drawn instead of the
           dumped texture with the same name:
             - keep the first 16 characters of the name (the hash); anything after
               them is ignored, so "0123456789abcdef_x4.png" works too;
             - any size, same proportions (2x, 4x or 8x the original is typical);
             - PNG with transparency where the original has it (255 = opaque);
             - subfolders are fine (they are searched too).
           Y in the game switches the pack on and off and reads this folder again,
           so you can drop new pictures in while playing.

Making the pictures: upscale the files in dump/ with any image upscaler (AI
upscalers do well on these photographic textures), into a folder of your choice,
then copy them over with

    python3 tools/textures.py import <that folder>

which matches the names, checks the proportions and reports what it took
(it also puts transparency back if the upscaler dropped it). With an upscaler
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


def dumped():
    if not os.path.isdir(DUMP):
        return {}
    out = {}
    for f in os.listdir(DUMP):
        m = NAME.match(f)
        if m and f.lower().endswith('.png'):
            out[m.group(1).lower()] = os.path.join(DUMP, f)
    return out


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


def kept():
    """Hashes whose original texture is always drawn (keep_original.txt)."""
    out = set()
    if os.path.exists(KEEP):
        with open(KEEP) as f:
            for line in f:
                m = NAME.match(line.strip())
                if m:
                    out.add(m.group(1).lower())
    return out


def size_of(path):
    from PIL import Image
    with Image.open(path) as im:
        return im.size


def cmd_status(_args):
    d, r = dumped(), replaced()
    print(f'folder: {FOLDER}')
    if not d:
        print('dump/: empty. Set "dump_textures = yes" in controls.txt and play to fill it.')
    else:
        total = sum(os.path.getsize(p) for p in d.values())
        print(f'dump/: {len(d)} textures, {total / 1e6:.1f} MB')
        rows = index_rows()
        sizes = {}
        for h in d:
            row = rows.get(h)
            key = f"{row['width']}x{row['height']}" if row else '?'
            sizes[key] = sizes.get(key, 0) + 1
        common = ', '.join(f'{k}: {v}' for k, v in sorted(sizes.items(), key=lambda kv: -kv[1])[:6])
        print(f'       sizes: {common}')
    test = {h for h, p in r.items() if os.sep + '_test' + os.sep in p}
    real = set(r) - test
    print(f'replace/: {len(real)} pictures' + (f' (+ {len(test)} test copies in replace/_test)' if test else ''))
    if d:
        covered = len(real & set(d))
        print(f'covered: {covered} of {len(d)} dumped textures ({100 * covered / len(d):.0f}%)')
    k = kept()
    if k:
        print(f'{len(k)} kept as the original (keep_original.txt)')
    unknown = real - set(d)
    if unknown and d:
        print(f'{len(unknown)} pictures in replace/ match no dumped texture (from places not dumped yet, or renamed?)')


def cmd_sheet(args):
    need_pillow()
    from PIL import Image, ImageDraw
    d = dumped()
    if not d:
        raise SystemExit('dump/ is empty')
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


def cmd_import(args):
    need_pillow()
    from PIL import Image
    if not args:
        raise SystemExit('usage: textures.py import FOLDER')
    src = args[0]
    d = dumped()
    os.makedirs(REPLACE, exist_ok=True)
    took = skipped = fixed = 0
    keep = kept()
    for base, _, files in os.walk(src):
        for f in sorted(files):
            m = NAME.match(f)
            if not m or not f.lower().endswith(('.png', '.webp', '.tif', '.tiff', '.jpg', '.jpeg')):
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
                took += 1
    print(f'{took} pictures copied into {REPLACE}' + (f', {skipped} skipped' if skipped else '') +
          (f'; transparency taken from the original for {fixed}' if fixed else ''))
    print('In the game, press Y twice (off, on) to read the folder again, or restart it.')


def find_upscaler():
    """(binary, models folder or None) of an installed Real-ESRGAN-style upscaler."""
    candidates = []
    if os.environ.get('UPSCALER'):
        candidates.append(os.environ['UPSCALER'])
    on_path = shutil.which('realesrgan-ncnn-vulkan')
    if on_path:
        candidates.append(on_path)
    candidates += [os.path.join(ROOT, 'third_party', 'realesrgan', 'realesrgan-ncnn-vulkan'),
                   '/Applications/Upscayl.app/Contents/Resources/bin/upscayl-bin']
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
    d = dumped()
    if not d:
        raise SystemExit('dump/ is empty: play with "dump_textures = yes" first')
    todo = {h: p for h, p in d.items() if h not in kept() and h not in text_plain()}
    if '--only-new' in args:
        have = replaced()
        todo = {h: p for h, p in todo.items() if h not in have}
    if not todo:
        print('every dumped texture has a picture already')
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
        print(f'upscaling {len(todo)} textures {scale}x with {os.path.basename(binary)}' + (f' ({model})' if model else ''))
        result = subprocess.run(cmd)
        if result.returncode != 0:
            raise SystemExit(f'the upscaler stopped with code {result.returncode}; nothing was imported')
        cmd_import([out])
    # Signs: the upscaler invents letters in small text. Check what was just made.
    check_text(sorted(todo))


def cmd_keep(args):
    if not args:
        raise SystemExit('usage: textures.py keep HASH [HASH...]  (the first characters of the name are enough)')
    d, r, k = dumped(), replaced(), kept()
    lines = open(KEEP).read().splitlines() if os.path.exists(KEEP) else [
        '# Textures drawn as the original even when replace/ has a picture for them',
        '# (one name per line; tools/textures.py upscale and import skip them).']
    for prefix in args:
        prefix = prefix.lower()
        matches = [h for h in d if h.startswith(prefix)] or ([prefix] if NAME.match(prefix) else [])
        if len(matches) != 1:
            print(f'{prefix}: {"no" if not matches else "several"} dumped textures match; give more characters')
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
    d = dumped()
    if not d:
        raise SystemExit('dump/ is empty: dump some textures first')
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
    os.makedirs(DUMP, exist_ok=True)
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
    d, r, k, plain = dumped(), replaced(), kept(), text_plain()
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
    d, r = dumped(), replaced()
    check_text(sorted(h for h in d if h in r))


COMMANDS = {
    'status': cmd_status, 'sheet': cmd_sheet, 'import': cmd_import, 'upscale': cmd_upscale, 'test-pack': cmd_test_pack,
    'remove-test-pack': cmd_remove_test_pack, 'readme': cmd_readme, 'keep': cmd_keep, 'text': cmd_text,
}

if __name__ == '__main__':
    if len(sys.argv) < 2 or sys.argv[1] not in COMMANDS:
        print(__doc__)
        sys.exit(1)
    COMMANDS[sys.argv[1]](sys.argv[2:])
