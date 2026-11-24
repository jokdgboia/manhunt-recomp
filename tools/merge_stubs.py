#!/usr/bin/env python3
"""Build the recompile config from Ghidra's function map plus the analyzer's
Sony-library stand-ins.

Ghidra's export finds accurate function boundaries but only names a few
library functions (mostly kernel calls). The PS2Recomp analyzer matched many
more against its SDK database, bound by address. Fix Ghidra's map (cap
overrunning ends, add code it left undecoded), then keep the analyzer's
bindings whose address is a function start in the fixed map; drop the rest.

Usage: python3 tools/merge_stubs.py
Reads  recomp/ghidra/manhunt_ghidra.toml, recomp/config.toml, recomp/ghidra/manhunt_functions.csv,
       extracted/ps2/SLUS_208.27
Writes recomp/ghidra/manhunt_functions_fixed.csv, recomp/ghidra/manhunt_merged.toml
and prints what it changed, kept and dropped.
"""
import csv
import os
import re
import tomllib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GHIDRA_TOML = os.path.join(ROOT, 'recomp', 'ghidra', 'manhunt_ghidra.toml')
QUICK_TOML = os.path.join(ROOT, 'recomp', 'config.toml')
CSV_PATH = os.path.join(ROOT, 'recomp', 'ghidra', 'manhunt_functions.csv')
OUT = os.path.join(ROOT, 'recomp', 'ghidra', 'manhunt_merged.toml')


def split(stub):
    name, _, addr = stub.partition('@')
    return name, int(addr, 16) if addr else None


with open(GHIDRA_TOML, 'rb') as f:
    ghidra = tomllib.load(f)['general']
with open(QUICK_TOML, 'rb') as f:
    quick = tomllib.load(f)['general']

# Ghidra sometimes gives a function a split body with a stray piece far away
# (one 28-byte function "ends" 2.2 MB later). The recompiler translates
# everything from Start to End, so cap every row's End at the next real
# function's start: compiled MIPS functions are contiguous.
FIXED_CSV = os.path.join(ROOT, 'recomp', 'ghidra', 'manhunt_functions_fixed.csv')
LABEL_PREFIXES = ('entry_', 'caseD_', 'default_', 'LAB_')
with open(CSV_PATH) as f:
    reader = csv.DictReader(f)
    fields = reader.fieldnames
    rows = list(reader)
func_starts = sorted({int(r['Start'], 16) for r in rows if not r['Name'].startswith(LABEL_PREFIXES)})
import bisect
capped = []
for r in rows:
    start, end = int(r['Start'], 16), int(r['End'], 16)
    i = bisect.bisect_right(func_starts, start)
    if i < len(func_starts) and func_starts[i] < end:
        capped.append((r['Name'], end - start, func_starts[i] - start))
        r['End'] = f'0x{func_starts[i]:08X}'
        r['Size'] = str(min(int(r['Size']), func_starts[i] - start))
fn_capped = [c for c in capped if not c[0].startswith(LABEL_PREFIXES)]
print(f'capped {len(fn_capped)} functions and {len(capped) - len(fn_capped)} labels at the next function start')
for name, old, new in sorted(fn_capped, key=lambda c: c[2] - c[1])[:5]:
    print(f'  {name}: span {old} -> {new} bytes')

# Ghidra leaves code it never reached undecoded: functions only called
# through pointers (C++ virtual methods, callbacks) and tails after calls it
# wrongly thought never return. The game still jumps there, and the runtime
# can only run code that was translated. Find those stretches between mapped
# functions, inside the main code area, and add them as functions: one start
# at the first real instruction, and one after every `jr $ra` return.
import struct
ELF = os.path.join(ROOT, 'extracted', 'ps2', 'SLUS_208.27')
CODE_END = 0x0045A588          # past this the segment holds data (and VU code blobs)
MAX_GAP = 16 * 1024            # longer uncovered stretches are data, not code
NOP, JR_RA = 0x00000000, 0x03E00008
# Primary opcodes the PS2's R5900 does not have; seeing one means data.
BAD_OPCODES = {0x13, 0x1D, 0x30, 0x32, 0x34, 0x35, 0x38, 0x3A, 0x3B, 0x3C, 0x3D}
with open(ELF, 'rb') as f:
    elf = f.read()
ph_off, = struct.unpack_from('<I', elf, 0x1C)
ph_num, = struct.unpack_from('<H', elf, 0x2C)
segments = [struct.unpack_from('<8I', elf, ph_off + 32 * i) for i in range(ph_num)]
_, seg_off, seg_va, _, seg_size, _, _, _ = max(segments, key=lambda s: s[4])


def word(addr):
    return struct.unpack_from('<I', elf, seg_off + addr - seg_va)[0]


covered = []
for r in sorted(rows, key=lambda r: int(r['Start'], 16)):
    s, e = int(r['Start'], 16), int(r['End'], 16)
    if covered and s <= covered[-1][1]:
        covered[-1][1] = max(covered[-1][1], e)
    else:
        covered.append([s, e])
gap_starts, gap_bytes, gaps_used = [], 0, 0
prev = seg_va
for s, e in covered + [[CODE_END, CODE_END]]:
    lo, hi = (prev + 3) & ~3, min(s, CODE_END)
    prev = max(prev, e)
    if hi - lo <= 0 or hi - lo > MAX_GAP:
        continue
    words = [(a, word(a)) for a in range(lo, hi, 4)]
    while words and words[0][1] == NOP:
        words.pop(0)
    while words and words[-1][1] == NOP:
        words.pop()
    if not words or any((x >> 26) in BAD_OPCODES for _, x in words):
        continue
    if not any(x == JR_RA or (x >> 26) in (0x02, 0x03, 0x04, 0x05) for _, x in words):
        continue  # no return, jump or branch at all: not code
    gaps_used += 1
    gap_bytes += words[-1][0] + 4 - words[0][0]
    begin = True
    for i, (a, x) in enumerate(words):
        if begin and x != NOP:
            gap_starts.append([a, None])
            begin = False
        if x == JR_RA:   # the next word is its delay slot; a new function may follow
            begin = None
        elif begin is None:
            begin = True
    # each piece runs to the next piece's start, or to the end of the stretch
    gap_end = words[-1][0] + 4
    for j in range(len(gap_starts) - 1, -1, -1):
        if gap_starts[j][1] is not None:
            break
        gap_starts[j][1] = gap_end
        gap_end = gap_starts[j][0]
for a, end in gap_starts:
    rows.append({'Name': f'FUN_{a:08x}', 'Start': f'0x{a:08X}', 'End': f'0x{end:08X}',
                 'Size': str(end - a)})
rows.sort(key=lambda r: int(r['Start'], 16))
print(f'filled {gaps_used} untranslated stretches ({gap_bytes} bytes) with {len(gap_starts)} functions')

# Function starts the map missed inside another mapped function: small C++
# virtual methods packed back to back, found when the runtime reported a call
# to an untranslated address ([guest-branch:missing-target]). Each splits the
# function that contains it.
EXTRA_STARTS = [
    0x0018CFE0,   # virtual method, called through a pointer from 0x267f44 when a level starts
]
# Found automatically: code addresses the game stores as pointers (C++ vtables
# and callback tables in data, or built in code with lui/addiu) that land inside
# a mapped function right after a return (plus any alignment padding). Code
# there can only be reached through such a pointer or a jump, so it is a
# function of its own.
_known = sorted((int(r['Start'], 16), int(r['End'], 16)) for r in rows)
_known_starts = {s_ for s_, _ in _known}
_known_keys = [s_ for s_, _ in _known]


def _inside(a):
    i = bisect.bisect_right(_known_keys, a) - 1
    return any(_known[j][0] < a < _known[j][1] for j in range(i, max(-1, i - 64), -1))


def _ends_function(w):
    # `jr $ra`, or `j` (a tail call, as in C++ thunks that forward a method)
    return w == JR_RA or (w >> 26) == 0x02


def _follows_return(a):
    # `a` must come after a function's last instruction AND its delay slot
    # (padding may follow); the word right after it is the delay slot, not a
    # new function.
    p_ = a - 4
    while p_ > seg_va and word(p_) == NOP:
        p_ -= 4
    if _ends_function(word(p_)):          # its delay slot was a nop we skipped
        return p_ <= a - 8
    return _ends_function(word(p_ - 4))   # p_ is the (non-nop) delay slot


def _code_pointer(w):
    return seg_va <= w < CODE_END and w % 4 == 0


# Only pointers that sit in a run of code pointers (vtables, callback tables):
# lone values that happen to look like code addresses (debug and exception
# metadata pairs them with flags or zeros) split real functions in the middle.
_pointers = set()
for a in range(CODE_END, seg_va + seg_size - 3, 4):          # data words
    w = word(a)
    if _code_pointer(w) and (_code_pointer(word(a - 4)) or _code_pointer(word(a + 4))):
        _pointers.add(w)
def _containing(a):
    i = bisect.bisect_right(_known_keys, a) - 1
    for j in range(i, max(-1, i - 64), -1):
        if _known[j][0] < a < _known[j][1]:
            return _known[j]
    return None


def _branch_crosses(a):
    # A real function boundary is never crossed by a branch or jump inside the
    # code that contains it (an if/else after a `j` would be).
    span = _containing(a)
    if span is None:
        return False
    for x in range(span[0], span[1], 4):
        w = word(x)
        op = w >> 26
        if op in (0x01, 0x04, 0x05, 0x06, 0x07, 0x14, 0x15, 0x16, 0x17):
            imm = w & 0xFFFF
            target = x + 4 + ((imm - 0x10000) if imm & 0x8000 else imm) * 4
        elif op == 0x02:
            target = ((x + 4) & 0xF0000000) | ((w & 0x03FFFFFF) << 2)
        else:
            continue
        if span[0] <= target < span[1] and ((x < a <= target) or (target < a <= x)):
            return True
    return False


auto_starts = sorted(t for t in _pointers
                     if t not in _known_starts and _inside(t) and _follows_return(t)
                     and not _branch_crosses(t))
print(f'found {len(auto_starts)} function starts inside mapped functions through pointers')
EXTRA_STARTS = sorted(set(EXTRA_STARTS) | set(auto_starts))

split_count = 0
for a in EXTRA_STARTS:
    for r in rows:
        s_, e_ = int(r['Start'], 16), int(r['End'], 16)
        if s_ < a < e_:
            r['End'] = f'0x{a:08X}'
            r['Size'] = str(a - s_)
            rows.append({'Name': f'FUN_{a:08x}', 'Start': f'0x{a:08X}', 'End': f'0x{e_:08X}', 'Size': str(e_ - a)})
            split_count += 1
            break
rows.sort(key=lambda r: int(r['Start'], 16))
print(f'split {split_count} functions at {len(EXTRA_STARTS)} extra starts')

# Bind library stand-ins against the final map, so functions recovered from
# the gaps above (sceMpegAddBs among them) get the runtime's handler too.
starts = {int(r['Start'], 16) for r in rows}
merged = {}           # address (or name) -> stub string
for stub in ghidra['stubs']:
    name, addr = split(stub)
    merged[addr if addr is not None else name] = stub

# Bindings worked out by hand from the code, where neither tool named the
# function. Each address was checked against what the function does.
MANUAL_STUBS = [
    # Calls sceCdLayerSearchFile(fp, name, 0); the analyzer named only that
    # callee. Used by the movie player (0x33ac10) and the file loader (0x3441c0).
    'sceCdSearchFile@0x00357FC8',
    # One-line readers of libmpeg's internal state (mp->sys at +0x40), between
    # sceMpegGetDecodeMode and sceMpegReset as in Sony's library. The runtime
    # keeps that state itself, so the game's copies would never see a movie
    # end. 0x35f7c8 returns sys[0] (polled in the picture loop at 0x33c410);
    # 0x35f7d8 returns sys[4] == 0, the field the runtime's sceMpegReset clears.
    'sceMpegIsEnd@0x0035F7C8',
    'sceMpegIsRefBuffEmpty@0x0035F7D8',
]

# Bindings to leave out, so the game's own code runs instead. The analyzer
# bound two of Sony's sceGifPk packet helpers, but the rest of that family
# runs as game code; the runtime's AddGsAD keeps the open DMA tag's qwc up to
# date while the game's own Terminate adds the block size on top, so every
# tag was counted twice and DMA chains (movie frame uploads among them) broke.
DROP_STUBS = {'sceGifPkAddGsAD', 'sceGifPkCloseGifTag'}

kept, dropped, conflicts = [], [], []
merged = {k: v for k, v in merged.items() if split(v)[0] not in DROP_STUBS}
for stub in MANUAL_STUBS + quick['stubs']:
    if split(stub)[0] in DROP_STUBS:
        dropped.append(stub)
        continue
    name, addr = split(stub)
    if addr is None or addr not in starts:
        dropped.append(stub)
        continue
    if addr in merged:
        if split(merged[addr])[0] != name:
            conflicts.append((merged[addr], stub))  # Ghidra's binding wins
        continue
    merged[addr] = stub
    kept.append(stub)

with open(FIXED_CSV, 'w', newline='') as f:
    w = csv.DictWriter(f, fieldnames=fields)
    w.writeheader()
    w.writerows(rows)

stubs = sorted(merged.values(), key=lambda s: split(s)[1] or 0)
with open(GHIDRA_TOML) as f:
    text = f.read()
block = 'stubs = [\n' + ''.join(f'    "{s}",\n' for s in stubs) + ']'
text, n = re.subn(r'(?m)^stubs = \[.*?^\]', block, text, count=1, flags=re.S)
if n != 1:
    raise SystemExit('could not find the stubs list in the Ghidra config')
text, n = re.subn(r'(?m)^ghidra_output = ".*"$', f'ghidra_output = "{FIXED_CSV}"', text, count=1)
if n != 1:
    raise SystemExit('could not find ghidra_output in the Ghidra config')
with open(OUT, 'w') as f:
    f.write(text)

print(f'Ghidra stand-ins: {len(ghidra["stubs"])}, analyzer stand-ins kept: {len(kept)}, '
      f'dropped (not a Ghidra function start): {len(dropped)}, conflicts (Ghidra kept): {len(conflicts)}')
print(f'total stand-ins: {len(stubs)} -> {os.path.relpath(OUT, ROOT)}')
for s in dropped:
    print('  dropped', s)
for g, q in conflicts:
    print('  conflict', g, 'vs', q)
