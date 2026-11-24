#!/usr/bin/env python3
"""Minimal MIPS-I disassembler for PS2 IOP modules (IRX) inside SYSTEM/ALL.IRX.

Usage: python3 tools/irxdis.py MODULE_INDEX [START END]   (offsets in module address space)
       python3 tools/irxdis.py MODULE_INDEX --find-imm 0x6579
Annotates import stubs (library name + function number) and string literals.
"""
import re, struct, sys, os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ALL = open(os.path.join(ROOT, 'recomp/game/SYSTEM/ALL.IRX'), 'rb').read()
R = ['zero', 'at', 'v0', 'v1', 'a0', 'a1', 'a2', 'a3', 't0', 't1', 't2', 't3', 't4', 't5', 't6', 't7',
     's0', 's1', 's2', 's3', 's4', 's5', 's6', 's7', 't8', 't9', 'k0', 'k1', 'gp', 'sp', 'fp', 'ra']


def modules():
    offs = [m.start() for m in re.finditer(rb'\x7fELF\x01\x01\x01', ALL)] + [len(ALL)]
    return [ALL[offs[i]:offs[i + 1]] for i in range(len(offs) - 1)]


def load(seg):
    """Return (image bytes at vaddr 0, relocation set) for an IRX ELF."""
    phoff = struct.unpack_from('<I', seg, 28)[0]
    phnum = struct.unpack_from('<H', seg, 44)[0]
    img = bytearray()
    for p in range(phnum):
        typ, off, va, pa, fsz, msz = struct.unpack_from('<6I', seg, phoff + p * 32)
        if typ == 1:
            if len(img) < va + msz:
                img.extend(b'\0' * (va + msz - len(img)))
            img[va:va + fsz] = seg[off:off + fsz]
    return bytes(img)


def imports(img):
    out = {}
    i = 0
    while i < len(img) - 20:
        if struct.unpack_from('<I', img, i)[0] == 0x41E00000:
            name = img[i + 12:i + 20].split(b'\0')[0].decode('latin1')
            j = i + 20
            while j + 8 <= len(img):
                a, b = struct.unpack_from('<II', img, j)
                if a != 0x03E00008 or (b >> 16) != 0x2400:
                    break
                out[j] = f'{name}#{b & 0xffff}'
                j += 8
            i = j
        else:
            i += 4
    return out


def cstr(img, a):
    if not 0 <= a < len(img):
        return None
    s = img[a:a + 100].split(b'\0')[0]
    if 3 <= len(s) and all(32 <= c < 127 or c in (9, 10) for c in s):
        return s.decode().replace('\n', '\\n')
    return None


def dis1(w, pc):
    op = w >> 26; rs = (w >> 21) & 31; rt = (w >> 16) & 31; rd = (w >> 11) & 31
    sa = (w >> 6) & 31; fn = w & 63; imm = w & 0xffff; simm = imm - 0x10000 if imm & 0x8000 else imm
    tgt = ((pc + 4) & 0xF0000000) | ((w & 0x3FFFFFF) << 2)
    br = pc + 4 + (simm << 2)
    if w == 0:
        return 'nop', None
    if op == 0:
        names = {0: 'sll', 2: 'srl', 3: 'sra', 4: 'sllv', 6: 'srlv', 7: 'srav', 8: 'jr', 9: 'jalr', 12: 'syscall', 13: 'break',
                 16: 'mfhi', 17: 'mthi', 18: 'mflo', 19: 'mtlo', 24: 'mult', 25: 'multu', 26: 'div', 27: 'divu',
                 32: 'add', 33: 'addu', 34: 'sub', 35: 'subu', 36: 'and', 37: 'or', 38: 'xor', 39: 'nor', 42: 'slt', 43: 'sltu'}
        n = names.get(fn, f'special{fn}')
        if fn in (0, 2, 3):
            return f'{n} ${R[rd]}, ${R[rt]}, {sa}', None
        if fn in (4, 6, 7):
            return f'{n} ${R[rd]}, ${R[rt]}, ${R[rs]}', None
        if fn == 8:
            return f'jr ${R[rs]}', None
        if fn == 9:
            return f'jalr ${R[rd]}, ${R[rs]}', None
        if fn in (16, 18):
            return f'{n} ${R[rd]}', None
        if fn in (17, 19):
            return f'{n} ${R[rs]}', None
        if fn in (24, 25, 26, 27):
            return f'{n} ${R[rs]}, ${R[rt]}', None
        if fn in (12, 13):
            return n, None
        return f'{n} ${R[rd]}, ${R[rs]}, ${R[rt]}', None
    if op == 1:
        n = {0: 'bltz', 1: 'bgez', 16: 'bltzal', 17: 'bgezal'}.get(rt, f'regimm{rt}')
        return f'{n} ${R[rs]}, {br:#x}', br
    if op == 2:
        return f'j {tgt:#x}', tgt
    if op == 3:
        return f'jal {tgt:#x}', tgt
    if op in (4, 5):
        n = 'beq' if op == 4 else 'bne'
        return f'{n} ${R[rs]}, ${R[rt]}, {br:#x}', br
    if op in (6, 7):
        n = 'blez' if op == 6 else 'bgtz'
        return f'{n} ${R[rs]}, {br:#x}', br
    alu = {8: 'addi', 9: 'addiu', 10: 'slti', 11: 'sltiu', 12: 'andi', 13: 'ori', 14: 'xori'}
    if op in alu:
        v = simm if op in (8, 9, 10, 11) else imm
        return f'{alu[op]} ${R[rt]}, ${R[rs]}, {v:#x}' if v >= 0 else f'{alu[op]} ${R[rt]}, ${R[rs]}, -{-v:#x}', None
    if op == 15:
        return f'lui ${R[rt]}, {imm:#x}', None
    if op == 16:
        if rs == 0:
            return f'mfc0 ${R[rt]}, ${rd}', None
        if rs == 4:
            return f'mtc0 ${R[rt]}, ${rd}', None
        return f'cop0 {w:#x}', None
    mem = {32: 'lb', 33: 'lh', 34: 'lwl', 35: 'lw', 36: 'lbu', 37: 'lhu', 38: 'lwr', 40: 'sb', 41: 'sh', 42: 'swl', 43: 'sw', 46: 'swr'}
    if op in mem:
        off = f'{simm:#x}' if simm >= 0 else f'-{-simm:#x}'
        return f'{mem[op]} ${R[rt]}, {off}(${R[rs]})', None
    return f'.word {w:#010x}', None


def main():
    mods = modules()
    k = int(sys.argv[1])
    img = load(mods[k - 1])
    imp = imports(img)
    if len(sys.argv) > 2 and sys.argv[2] == '--find-imm':
        v = int(sys.argv[3], 16)
        for i in range(0, len(img) - 3, 4):
            w = struct.unpack_from('<I', img, i)[0]
            if (w >> 26) in (9, 13, 15) and (w & 0xffff) == v:
                print(hex(i), dis1(w, i)[0])
        return
    if len(sys.argv) > 2 and sys.argv[2] == '--imports':
        for a, n in sorted(imp.items()):
            print(hex(a), n)
        return
    if len(sys.argv) > 2 and sys.argv[2] == '--exports':
        for i in range(0, len(img) - 20, 4):
            if struct.unpack_from('<I', img, i)[0] == 0x41C00000:
                name = img[i + 12:i + 20].split(b'\0')[0].decode('latin1')
                j = i + 20
                n = 0
                while j + 4 <= len(img):
                    f = struct.unpack_from('<I', img, j)[0]
                    if f == 0:
                        break
                    print(f'{name}#{n} -> {f:#x}')
                    n += 1
                    j += 4
        return
    if len(sys.argv) > 2 and sys.argv[2] == '--callers':
        t = int(sys.argv[3], 16)
        for i in range(0, len(img) - 3, 4):
            w = struct.unpack_from('<I', img, i)[0]
            if (w >> 26) == 3 and ((w & 0x3FFFFFF) << 2) == t:
                print(hex(i))
        return
    s = int(sys.argv[2], 16) if len(sys.argv) > 2 else 0
    e = int(sys.argv[3], 16) if len(sys.argv) > 3 else min(len(img), s + 0x200)
    hi = {}
    for pc in range(s, e, 4):
        w = struct.unpack_from('<I', img, pc)[0]
        t, tgt = dis1(w, pc)
        note = ''
        if tgt is not None and tgt in imp:
            note = imp[tgt]
        op = w >> 26; rs = (w >> 21) & 31; rt = (w >> 16) & 31; imm = w & 0xffff
        simm = imm - 0x10000 if imm & 0x8000 else imm
        if op == 15:
            hi[rt] = imm << 16
        elif op in (9, 13) and rs in hi:
            v = (hi[rs] + (simm if op == 9 else imm)) & 0xffffffff
            st = cstr(img, v)
            note += f' "{st}"' if st else f' ={v:#x}'
        print(f'{pc:#07x}  {w:08x}  {t:40s} {note}')


main()
