#!/usr/bin/env python3
"""Annotated disassembly of recompiled functions.

Usage: python3 tools/eedis.py ADDR_OR_NAME [...]
Reads the per-instruction comments of recomp/ghidra/output/*.cpp and adds
stub names, string literals (lui/addiu pairs) and callee names.
"""
import csv, os, re, sys, tomllib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, 'recomp/ghidra/output')
ELF = open(os.path.join(ROOT, 'extracted/ps2/SLUS_208.27'), 'rb').read()


def cstr(addr):
    off = 0x100 + addr - 0x100000
    if not 0 <= off < len(ELF):
        return b''
    return ELF[off:off + 96].split(b'\0')[0]


stubs = {}
for s in tomllib.load(open(os.path.join(ROOT, 'recomp/ghidra/manhunt_merged.toml'), 'rb'))['general']['stubs']:
    n, _, a = s.partition('@')
    stubs[int(a, 16)] = n
rows = list(csv.DictReader(open(os.path.join(ROOT, 'recomp/ghidra/manhunt_functions_fixed.csv'))))
by_name = {r['Name']: r for r in rows}
by_start = {int(r['Start'], 16): r for r in rows}
files = {}
for f in os.listdir(OUT):
    m = re.match(r'(?:FUN|entry|[A-Za-z_0-9]+?)_0x([0-9a-f]+)\.cpp$', f)
    if m:
        files.setdefault(int(m.group(1), 16), []).append(f)


def find(arg):
    if arg in by_name:
        r = by_name[arg]
    else:
        a = int(arg, 16)
        r = by_start.get(a)
        if r is None:
            r = next((x for x in rows if int(x['Start'], 16) <= a < int(x['End'], 16)), None)
    return r


def dis(arg):
    r = find(arg)
    if r is None:
        print('not found', arg)
        return
    s, e = int(r['Start'], 16), int(r['End'], 16)
    print(f"== {r['Name']} {s:#x}-{e:#x}")
    lines = {}
    for a, fl in files.items():
        if s <= a < e:
            for f in fl:
                for l in open(os.path.join(OUT, f)):
                    mm = re.match(r'\s*// (0x[0-9a-f]+): 0x[0-9a-f]+\s+(.*)', l)
                    if mm:
                        lines[int(mm.group(1), 16)] = mm.group(2)
    hi = {}
    for a in sorted(lines):
        if not s <= a < e:
            continue
        t = lines[a]
        extra = ''
        m = re.search(r'func_([0-9A-F]+)', t)
        if m:
            tgt = int(m.group(1), 16)
            extra = stubs.get(tgt, '')
            if not extra and tgt in by_start and not by_start[tgt]['Name'].startswith('FUN_'):
                extra = by_start[tgt]['Name']
        mm = re.match(r'lui\s+\$(\w+), 0x([0-9A-F]+)', t)
        if mm:
            hi[mm.group(1)] = int(mm.group(2), 16) << 16
        mm = re.match(r'(?:addiu|ori)\s+\$(\w+), \$(\w+), (-?0x[0-9A-F]+)', t)
        if mm and mm.group(2) in hi:
            val = (hi[mm.group(2)] + int(mm.group(3), 16)) & 0xffffffff
            st = cstr(val)
            if 3 < len(st) < 90 and all(32 <= c < 127 or c in (9, 10) for c in st):
                extra += ' "' + st.decode().replace('\n', '\\n') + '"'
            else:
                extra += f' ={val:#x}'
        print(f'{a:#x}  {t[:60]:60s} {extra}')


for arg in sys.argv[1:]:
    dis(arg)
