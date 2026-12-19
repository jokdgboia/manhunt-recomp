#!/usr/bin/env python3
"""The game's 3D-unit (VU1) programs as places in the game program, so that every
build can rebuild them from the player's own disc.

tools/vu1_aot.py translates VU1 programs to C++, which makes the 3D unit about
twice as fast. It reads a capture: the 16 KB program-memory images a run of the
game saw (PS2X_VU1CAPTURE=<dir> writes img_<hash>.bin) and their entry points
(entries.txt). The images are the game's own code, so they stay out of the
repository. The recipe (tools/vu1_recipe.txt) holds only where their parts are
in the game program (SLUS_208.27): offsets and lengths, no code.

    python3 tools/vu1_recipe.py make CAPTURE_DIR [PROGRAM]   the recipe from a capture
    python3 tools/vu1_recipe.py build OUT_DIR [PROGRAM]      the capture again, from the recipe

PROGRAM is extracted/ps2/SLUS_208.27 unless given. "python3 tools/vu1_aot.py --recipe
OUT_DIR" translates straight from the recipe (tools/build.py does that). Both end
with code 3 when the program is not the one the recipe was made from (another
version of the game); the game then runs its 3D programs in the interpreter.
"""
import hashlib
import os
import sys

TOOLS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TOOLS)
RECIPE = os.path.join(TOOLS, 'vu1_recipe.txt')
PROGRAM = os.path.join(ROOT, 'extracted', 'ps2', 'SLUS_208.27')
CODE_SIZE = 0x4000
WRONG_PROGRAM = 3


def program_id(data):
    return f'{len(data)} {hashlib.sha1(data).hexdigest()}'


def read_capture(cap_dir):
    images = {}
    for name in sorted(os.listdir(cap_dir)):
        if name.startswith('img_') and name.endswith('.bin'):
            with open(os.path.join(cap_dir, name), 'rb') as f:
                data = f.read()
            if len(data) == CODE_SIZE:
                images[name[4:-4]] = data
    entries = {}
    with open(os.path.join(cap_dir, 'entries.txt')) as f:
        for line in f:
            fields = line.split()
            if len(fields) >= 3 and fields[0] in images:
                entries.setdefault(fields[0], set()).add((int(fields[1], 16), fields[2]))
    return images, entries


def longest_copy(program, image, at):
    """(program offset, length) of the longest run of whole instruction pairs from
    image[at:] that is somewhere in the program, or None."""
    lo, hi = 0, (len(image) - at) // 8
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if program.find(image[at:at + mid * 8]) >= 0:
            lo = mid
        else:
            hi = mid - 1
    if lo == 0:
        return None
    return program.find(image[at:at + lo * 8]), lo * 8


def copies_for(program, image):
    """Greedy, longest run first: [(image offset, program offset, length)], and the
    image offsets of non-zero pairs that are nowhere in the program."""
    copies, missing = [], []
    at = 0
    while at < len(image):
        if not any(image[at:at + 8]):
            at += 8
            continue
        found = longest_copy(program, image, at)
        if not found:
            missing.append(at)
            at += 8
            continue
        offset, length = found
        while length > 8 and not any(image[at + length - 8:at + length]):
            length -= 8   # zero pairs at the end need no copying
        copies.append((at, offset, length))
        at += length
    return copies, missing


def rebuild(program, copies):
    image = bytearray(CODE_SIZE)
    for at, offset, length in copies:
        image[at:at + length] = program[offset:offset + length]
    return bytes(image)


def reachable_blocks(code, pcs):
    """The blocks tools/vu1_aot.py translates from these entry points (its main loop)."""
    if TOOLS not in sys.path:
        sys.path.insert(0, TOOLS)
    import vu1_aot
    seen, blocks, work = set(), set(), sorted(pcs)
    while work:
        pc = work.pop()
        if pc in seen or pc % 8 or pc >= CODE_SIZE:
            continue
        seen.add(pc)
        n = vu1_aot.scan_block(code, pc)
        if n == 0:
            continue
        blk = vu1_aot.Block(code, pc, n)
        if blk.refuse:
            continue
        blocks.add((pc, n, blk.hash))
        work.extend(blk.successors())
    return blocks


def read_recipe():
    program, images, current = None, {}, None
    with open(RECIPE) as f:
        for line in f:
            fields = line.split()
            if not fields or fields[0].startswith('#'):
                continue
            if fields[0] == 'program':
                program = ' '.join(fields[1:])
            elif fields[0] == 'image':
                current = images.setdefault(fields[1], {'copies': [], 'entries': []})
            elif fields[0] == 'copy':
                current['copies'].append(tuple(int(x, 16) for x in fields[1:4]))
            elif fields[0] == 'entry':
                current['entries'].append((int(fields[1], 16), fields[2]))
    return program, images


def load_program(args):
    path = args[0] if args else PROGRAM
    if not os.path.exists(path):
        raise SystemExit(f'{path} is missing (python3 tools/build.py unpacks the disc)')
    with open(path, 'rb') as f:
        return f.read()


def make(cap_dir, args):
    program = load_program(args)
    images, entries = read_capture(cap_dir)
    lines = ['# The 3D-unit (VU1) programs the game runs, as places in its program (see',
             '# tools/vu1_recipe.py): per program-memory image, "copy <image offset> <program',
             '# offset> <length>" (hex, bytes) and the entry points seen ("entry <pc> <S|R|J>").',
             f'program {program_id(program)}']
    copies_total, missing_total, lost, blocks_total = 0, 0, set(), set()
    for h in sorted(images):
        image = images[h]
        copies, missing = copies_for(program, image)
        copies_total += len(copies)
        missing_total += len(missing)
        lines.append(f'image {h}')
        lines += [f'copy {at:04x} {offset:06x} {length:x}' for at, offset, length in copies]
        lines += [f'entry {pc:04x} {kind}' for pc, kind in sorted(entries.get(h, ()))]
        pcs = {pc for pc, _ in entries.get(h, ())}
        want = reachable_blocks(image, pcs)
        got = reachable_blocks(rebuild(program, copies), pcs)
        blocks_total |= want
        lost |= want - got
    with open(RECIPE, 'w', newline='\n') as f:
        f.write('\n'.join(lines) + '\n')
    print(f'{len(images)} images -> {copies_total} copies in {os.path.relpath(RECIPE, ROOT)}; '
          f'{missing_total} non-zero pairs are not in the program')
    print(f'blocks the translator uses: {len(blocks_total) - len(lost)} of {len(blocks_total)} rebuilt exactly')


def capture_from_recipe(program_path=PROGRAM):
    """(images, entries) as read_capture gives them, rebuilt from the recipe and the
    game program; ends with code 3 when the program is another version."""
    program = load_program([program_path])
    wanted, recipe = read_recipe()
    if program_id(program) != wanted:
        print(f'the game program is not the one tools/vu1_recipe.txt was made from '
              f'({program_id(program)}, not {wanted}): another version of the game?')
        sys.exit(WRONG_PROGRAM)
    images = {h: rebuild(program, image['copies']) for h, image in recipe.items()}
    entries = {h: set(image['entries']) for h, image in recipe.items()}
    return images, entries


def build(out_dir, args):
    images, entries = capture_from_recipe(*args[:1])
    os.makedirs(out_dir, exist_ok=True)
    for h, image in sorted(images.items()):
        with open(os.path.join(out_dir, f'img_{h}.bin'), 'wb') as f:
            f.write(image)
    with open(os.path.join(out_dir, 'entries.txt'), 'w', newline='\n') as f:
        f.write(''.join(f'{h} {pc:04x} {kind}\n' for h in sorted(entries) for pc, kind in sorted(entries[h])))
    print(f'{len(images)} program-memory images rebuilt into {out_dir}')


def main():
    args = sys.argv[1:]
    if len(args) < 2 or args[0] not in ('make', 'build'):
        raise SystemExit(__doc__)
    (make if args[0] == 'make' else build)(args[1], args[2:])


if __name__ == '__main__':
    main()
