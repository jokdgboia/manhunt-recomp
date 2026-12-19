#!/usr/bin/env python3
"""Translate captured VU1 microcode into C++ blocks (ahead-of-time VU1).

Run the game with PS2X_VU1CAPTURE=<dir> first: the runner saves every
distinct 16 KB micro-memory image a VU1 program runs in (img_<hash>.bin) and
the entry points it saw (entries.txt: "<image hash> <pc> <S|R|J>"). This
script finds every block reachable from those entries through static
branches and writes C++ that does exactly what VU1Interpreter's fast mode
does for those pairs (see PS2Recomp/ps2xRuntime/include/runtime/ps2_vu1_aot.h).

Usage: python3 tools/vu1_aot.py CAPTURE_DIR OUT_DIR [--parts N]
       python3 tools/vu1_aot.py --recipe OUT_DIR [--parts N]
Writes OUT_DIR/vu1aot_part<NN>.cpp and OUT_DIR/vu1aot_index.cpp, only those whose
text changed (OUT_DIR is normally PS2Recomp/ps2xRuntime/src/lib/vu/aot). With
--recipe, the capture is rebuilt from the game program with tools/vu1_recipe.txt
(see tools/vu1_recipe.py): the programs the game was seen to run, no play needed.

The decoding below ports VU1Interpreter::decodeUpperUsage/decodeLowerUsage
and the semantics of execUpper/execLower one to one; keep them in step.
"""
import glob
import os
import struct
import sys

CODE_SIZE = 0x4000
DATA_MASK = 0x3FF0          # 16 KB data memory, qword-aligned addresses
MAX_PAIRS = 256             # kVu1AotMaxPairs
BRANCH_OPS = {0x20, 0x21, 0x24, 0x25, 0x28, 0x29, 0x2C, 0x2D, 0x2E, 0x2F}
FMAC_LATENCY = 4


def fnv1a(data):
    h = 1469598103934665603
    for b in data:
        h = ((h ^ b) * 1099511628211) & 0xFFFFFFFFFFFFFFFF
    return h


def DEST(i): return (i >> 21) & 0xF
def FT(i): return (i >> 16) & 0x1F
def FS(i): return (i >> 11) & 0x1F
def FD(i): return (i >> 6) & 0x1F
def VIT(i): return (i >> 16) & 0xF
def VIS(i): return (i >> 11) & 0xF
def VID(i): return (i >> 6) & 0xF


def IMM11(i):
    v = i & 0x7FF
    return v - 0x800 if v & 0x400 else v


def LANE(c): return 1 << (3 - c)


def lanes_of(mask):
    return [c for c in range(4) if mask & LANE(c)]


def norm_bits(b):
    """normalizeOperand on raw float bits."""
    e = (b >> 23) & 0xFF
    if e == 0:
        return b & 0x80000000
    if e == 0xFF:
        return (b & 0x80000000) | 0x7F7FFFFF
    return b


class Usage:
    def __init__(self):
        self.vf_read = []          # [[reg, lanes]], at most 2 registers
        self.vf_write = [0, 0]
        self.vi_read = 0
        self.vi_write = 0
        self.acc_read = 0
        self.acc_write = 0
        self.latency = 0
        self.vf_latency = 0
        self.vi_latency = 0
        self.pipeline = 'none'
        self.wait_q = False
        self.wait_p = False
        self.delays_branch = False
        self.reserved = False

    def add_vf_read(self, reg, lanes):
        if lanes == 0:
            return
        for a in self.vf_read:
            if a[0] == reg:
                a[1] |= lanes
                return
        if len(self.vf_read) < 2:
            self.vf_read.append([reg, lanes])

    def add_vf_write(self, reg, lanes):
        if reg == 0 or lanes == 0:
            return
        if self.vf_write[0] == 0:
            self.vf_write = [reg, lanes]
        elif self.vf_write[0] == reg:
            self.vf_write[1] |= lanes

    def read_vi(self, r):
        if r:
            self.vi_read |= 1 << r

    def write_vi(self, r):
        if r:
            self.vi_write |= 1 << r

    def vf_read_lanes(self, reg):
        for r, l in self.vf_read:
            if r == reg:
                return l
        return 0


PRODUCT_SUM = {0x08, 0x09, 0x0A, 0x0B, 0x0C, 0x0D, 0x0E, 0x0F, 0x21, 0x23, 0x25, 0x27, 0x29, 0x2D, 0x2E}


def upper_special(upper):
    return (upper & 3) | ((upper >> 4) & 0x7C)


def decode_upper_usage(upper):
    u = Usage()
    u.pipeline = 'fmac'
    u.latency = FMAC_LATENCY
    op = upper & 0x3F
    dest, fs, ft, fd = DEST(upper), FS(upper), FT(upper), FD(upper)
    if op <= 0x2F:
        u.add_vf_read(fs, dest)
        u.add_vf_write(fd, dest)
        if op <= 0x1B:
            u.add_vf_read(ft, LANE(op & 3))
        elif op >= 0x28:
            u.add_vf_read(ft, 0xE if op == 0x2E else dest)
        if op in PRODUCT_SUM:
            u.acc_read = dest
        return u
    if op >= 0x3C:
        sp = upper_special(upper)
        writes_acc = (sp <= 0x0F or 0x18 <= sp <= 0x1C or sp == 0x1E or
                      0x20 <= sp <= 0x2A or 0x2C <= sp <= 0x2E)
        if writes_acc:
            u.add_vf_read(fs, dest)
            if sp <= 0x1B:
                u.add_vf_read(ft, LANE(sp & 3))
            elif 0x28 <= sp <= 0x2E:
                u.add_vf_read(ft, 0xE if sp == 0x2E else dest)
            u.acc_write = dest
            if 0x08 <= sp <= 0x0F or sp in (0x21, 0x23, 0x25, 0x27, 0x29, 0x2D):
                u.acc_read = dest
        elif 0x10 <= sp <= 0x17 or sp == 0x1D:
            u.add_vf_read(fs, dest)
            u.add_vf_write(ft, dest)
        elif sp == 0x1F:
            u.add_vf_read(fs, 0xE)
            u.add_vf_read(ft, 0x1)
        elif sp not in (0x2F, 0x30):
            u.reserved = True
        return u
    u.reserved = True
    return u


EFU_LATENCY = {0x70: 11, 0x71: 18, 0x72: 18, 0x73: 24, 0x74: 54, 0x75: 54, 0x76: 12, 0x77: 18,
               0x78: 12, 0x79: 29, 0x7A: 12, 0x7C: 54, 0x7D: 44}


def lower_special(lower):
    return (lower & 3) | ((lower >> 4) & 0x7C)


def decode_lower_usage(lower):
    u = Usage()
    if lower == 0 or lower == 0x8000033C:
        return u
    op = (lower >> 25) & 0x7F
    vft, vfs = FT(lower), FS(lower)
    vit, vis, vid = VIT(lower), VIS(lower), VID(lower)
    dest = DEST(lower)
    if op == 0x00:
        u.pipeline, u.latency = 'lsu', 4
        u.read_vi(vis)
        u.add_vf_write(vft, dest)
    elif op == 0x01:
        u.pipeline, u.latency = 'lsu', 1
        u.read_vi(vit)
        u.add_vf_read(vfs, dest)
    elif op == 0x04:
        u.pipeline, u.latency = 'lsu', 4
        u.read_vi(vis)
        u.write_vi(vit)
    elif op == 0x05:
        u.pipeline, u.latency = 'lsu', 1
        u.read_vi(vis)
        u.read_vi(vit)
    elif op in (0x08, 0x09):
        u.pipeline, u.latency, u.delays_branch = 'ialu', 1, True
        u.read_vi(vis)
        u.write_vi(vit)
    elif op in (0x10, 0x12, 0x13):
        u.pipeline, u.latency = 'ialu', 1
        u.write_vi(1)
    elif op == 0x11:
        u.pipeline, u.latency = 'fmac', FMAC_LATENCY
    elif op in (0x14, 0x16, 0x17):
        u.pipeline, u.latency = 'ialu', 1
        u.write_vi(vit)
    elif op == 0x15:
        u.pipeline, u.latency = 'fmac', FMAC_LATENCY
    elif op in (0x18, 0x1A, 0x1B):
        u.pipeline, u.latency = 'ialu', 1
        u.read_vi(vis)
        u.write_vi(vit)
    elif op == 0x1C:
        u.pipeline, u.latency = 'ialu', 1
        u.write_vi(vit)
    elif op == 0x20:
        u.pipeline = 'branch'
    elif op == 0x21:
        u.pipeline, u.latency = 'branch', 1
        u.write_vi(vit)
    elif op == 0x24:
        u.pipeline = 'branch'
        u.read_vi(vis)
    elif op == 0x25:
        u.pipeline, u.latency = 'branch', 1
        u.read_vi(vis)
        u.write_vi(vit)
    elif op in (0x28, 0x29):
        u.pipeline = 'branch'
        u.read_vi(vis)
        u.read_vi(vit)
    elif op in (0x2C, 0x2D, 0x2E, 0x2F):
        u.pipeline = 'branch'
        u.read_vi(vis)
    elif op == 0x40:
        direct = lower & 0x3F
        if direct in (0x30, 0x31, 0x34, 0x35):
            u.pipeline, u.latency, u.delays_branch = 'ialu', 1, True
            u.read_vi(vis)
            u.read_vi(vit)
            u.write_vi(vid)
        elif direct == 0x32:
            u.pipeline, u.latency, u.delays_branch = 'ialu', 1, True
            u.read_vi(vis)
            u.write_vi(vit)
        elif direct < 0x3C:
            u.reserved = True
        else:
            sp = lower_special(lower)
            if sp in (0x30, 0x31):
                u.pipeline, u.latency = 'fmac', 4
                u.add_vf_read(vfs, 0xF if sp == 0x31 else dest)
                u.add_vf_write(vft, dest)
            elif sp in (0x34, 0x36):
                u.pipeline, u.latency, u.vi_latency, u.delays_branch = 'lsu', 4, 1, True
                u.read_vi(vis)
                u.write_vi(vis)
                u.add_vf_write(vft, dest)
            elif sp in (0x35, 0x37):
                u.pipeline, u.latency, u.delays_branch = 'lsu', 1, True
                u.read_vi(vit)
                u.write_vi(vit)
                u.add_vf_read(vfs, dest)
            elif sp == 0x38:
                u.pipeline, u.latency = 'fdiv', 7
                u.add_vf_read(vfs, LANE((lower >> 21) & 3))
                u.add_vf_read(vft, LANE((lower >> 23) & 3))
            elif sp == 0x39:
                u.pipeline, u.latency = 'fdiv', 7
                u.add_vf_read(vft, LANE((lower >> 23) & 3))
            elif sp == 0x3A:
                u.pipeline, u.latency = 'fdiv', 13
                u.add_vf_read(vfs, LANE((lower >> 21) & 3))
                u.add_vf_read(vft, LANE((lower >> 23) & 3))
            elif sp == 0x3B:
                u.pipeline, u.wait_q = 'fdiv', True
            elif sp == 0x3C:
                u.pipeline, u.latency, u.delays_branch = 'ialu', 1, True
                u.add_vf_read(vfs, LANE((lower >> 21) & 3))
                u.write_vi(vit)
            elif sp == 0x3D:
                u.pipeline, u.latency = 'fmac', 4
                u.read_vi(vis)
                u.add_vf_write(vft, dest)
            elif sp == 0x3E:
                u.pipeline, u.latency = 'lsu', 4
                u.read_vi(vis)
                u.write_vi(vit)
            elif sp == 0x3F:
                u.pipeline, u.latency = 'lsu', 1
                u.read_vi(vis)
                u.read_vi(vit)
            elif sp in (0x40, 0x41):
                u.pipeline, u.latency = 'fmac', 4
                u.add_vf_write(vft, dest)
            elif sp in (0x42, 0x43):
                u.pipeline, u.latency = 'ialu', 1
                u.add_vf_read(vfs, LANE((lower >> 21) & 3))
            elif sp == 0x64:
                u.pipeline, u.latency = 'fmac', 4
                u.add_vf_write(vft, dest)
            elif sp in (0x68, 0x69):
                u.pipeline, u.latency = 'ialu', 1
                u.write_vi(vit)
            elif sp == 0x6C:
                u.pipeline, u.latency = 'xgkick', 2
                u.read_vi(vis)
            elif sp in EFU_LATENCY:
                u.pipeline, u.latency = 'efu', EFU_LATENCY[sp]
                if 0x70 <= sp <= 0x73:
                    u.add_vf_read(vfs, 0xE)
                elif sp == 0x74:
                    u.add_vf_read(vfs, 0xC)
                elif sp == 0x75:
                    u.add_vf_read(vfs, 0xA)
                elif sp == 0x76:
                    u.add_vf_read(vfs, 0xF)
                else:
                    u.add_vf_read(vfs, LANE((lower >> 21) & 3))
            elif sp == 0x7B:
                u.pipeline, u.wait_p = 'efu', True
            else:
                u.reserved = True
    else:
        u.reserved = True
    return u


class Pair:
    def __init__(self, code, pc):
        self.pc = pc
        self.lower, self.upper = struct.unpack_from('<II', code, pc)
        up = self.upper
        self.ibit = bool(up & 0x80000000)
        self.ebit = bool(up & 0x40000000)
        self.mbit = bool(up & 0x20000000)
        self.dbit = bool(up & 0x10000000)
        self.tbit = bool(up & 0x08000000)
        self.uu = decode_upper_usage(up)
        self.lu = Usage() if self.ibit else decode_lower_usage(self.lower)
        self.shadow = 0
        self.suppressed = 0
        w = self.uu.vf_write[0]
        if w and (self.lu.vf_read_lanes(w) or self.lu.vf_write[0] == w):
            self.shadow = w
            if self.lu.vf_write[0] == w:
                self.suppressed = w
        self.is_branch = (not self.ibit) and ((self.lower >> 25) & 0x7F) in BRANCH_OPS
        self.k = 0            # index in its block (set by emit_block)
        self.fmac = False     # upper is an FMAC op with flags (set by emit_upper)
        self.flush = False    # observes or queues flags itself (set by emit_block)
        # VI backup for the next pair's branch (recordViWriteForBranch).
        mask = self.lu.vi_write & 0xFFFE
        self.backup_reg = 0
        if mask and self.lu.delays_branch:
            self.backup_reg = (mask & -mask).bit_length() - 1


def scan_block(code, pc):
    """vu1AotBlockPairs."""
    n = 0
    p = pc
    while True:
        if p + 8 > len(code):
            return 0
        lower, upper = struct.unpack_from('<II', code, p)
        n += 1
        ibit = upper >> 31
        ebit = (upper >> 30) & 1
        if ((not ibit) and ((lower >> 25) & 0x7F) in BRANCH_OPS) or ebit:
            return 0 if p + 16 > len(code) else n + 1
        if n >= MAX_PAIRS:
            return n
        p += 8


def wrap(pc):
    return 0 if pc >= CODE_SIZE else pc


class Block:
    def __init__(self, code, pc, n):
        self.pc = pc
        self.n = n
        self.data = bytes(code[pc:pc + n * 8])
        self.hash = fnv1a(self.data)
        self.pairs = [Pair(code, pc + i * 8) for i in range(n)]
        self.refuse = None
        self.kind = 'linear'
        last = self.pairs[-1]
        if n >= 2 and self.pairs[-2].is_branch:
            self.kind = 'branch'
        elif n >= 2 and self.pairs[-2].ebit:
            self.kind = 'ebit'
        for p in self.pairs:
            if p.uu.reserved or p.lu.reserved:
                self.refuse = 'reserved instruction'
            if p.dbit or p.tbit:
                self.refuse = 'D/T bit'
        if self.kind in ('branch', 'ebit'):
            if last.is_branch or last.ebit:
                self.refuse = 'branch or E bit in a delay slot'
            if self.kind == 'branch' and self.pairs[-2].ebit:
                self.refuse = 'E bit on a branch'
        self.fallthrough = wrap(pc + n * 8)

    def successors(self):
        if self.kind == 'linear':
            return [self.fallthrough]
        if self.kind == 'ebit':
            return [self.fallthrough]
        b = self.pairs[-2]
        op = (b.lower >> 25) & 0x7F
        target = (b.pc + 8 + IMM11(b.lower) * 8) & 0x3FFF
        if op == 0x20:
            return [target]
        if op == 0x21:
            return [target, self.fallthrough]
        if op == 0x24:
            return []
        if op == 0x25:
            return [self.fallthrough]
        return [target, self.fallthrough]


# ---------------------------------------------------------------------------
# C++ emission


def hx(v):
    return f'0x{v:X}u'


class Emitter:
    def __init__(self):
        self.lines = []

    def __call__(self, text, indent=2):
        self.lines.append('    ' * indent + text)


# Lean variants (LEAN while emitting them): no status flags, and MAC flags
# only where they can be seen. They run in micro memory where no instruction
# reads the status flag (FSEQ/FSAND/FSOR; the runtime scans each generation:
# vu1AotImageReadsStatus). FMEQ/FMAND/FMOR read the MAC flag, which holds what
# the last FMAC op whose 4-cycle latency has passed left: at a reader in pair
# k, the last FMAC op at or before k-4 or one in k-3..k-1 (a stall only makes
# more of them visible); after the block (the next block or the interpreter
# may read it), the last one at or before n-4 and those in the last three
# pairs. Only those FMAC ops compute flags (MAC_NEEDED), as in the full
# blocks; the others take the value-only path (FLAGLESS while emitting them):
# their exact path runs only where the value needs it (plain4: a denormal or
# infinite/NaN lane; product-sum ops also when a product leaves the float
# range, as before), never for flags alone. Values, clip flags, Q/P, stores,
# cycles, the MAC flag and the MAC entries a block leaves are those of the
# full variant; the status bits are not kept.
FLAGLESS = False
LEAN = False
MAC_NEEDED = set()
STATUS_READS = (0x14, 0x16, 0x17)   # FSEQ FSAND FSOR
MAC_READS = (0x18, 0x1A, 0x1B)      # FMEQ FMAND FMOR


# Operands known to be normalised already (normalizeOperand would return them
# unchanged): within a block, a lane last written by an FMAC op, MAX/MINI, ABS
# or ITOF holds a normal float or a signed zero, ACC after an FMAC op too, and
# I after an I-bit pair (its bits are normalised here). Reading such a lane
# skips A::N / A::N4. KNOWN is None outside a block's main emission (no
# skipping); VF0 is the constant (0,0,0,1). Loads, FTOI, MFIR/MFP and the
# interpreter's lower ops make a lane unknown again; MOVE/MR32 copy the state.
KNOWN = None


def known_vf(reg, lane):
    return KNOWN is not None and (reg == 0 or (reg, lane) in KNOWN)


def known_acc(lane):
    return KNOWN is not None and ('acc', lane) in KNOWN


def known_i():
    return KNOWN is not None and 'i' in KNOWN


def update_known(p, emitted):
    """KNOWN after pair p (its reads used the state before it)."""
    if KNOWN is None:
        return
    if 'A::lowerSlow(' in emitted:
        for key in [k for k in KNOWN if isinstance(k, tuple) and k[0] != 'acc']:
            KNOWN.discard(key)
    up = p.upper
    op = up & 0x3F
    writes = {}
    # Upper: which lanes it writes, and whether the result is normalised.
    reg, lanes = p.uu.vf_write
    if reg:
        if op <= 0x2F:
            normal = True                              # FMAC forms, MAX, MINI
        else:
            sp = upper_special(up)
            normal = (0x10 <= sp <= 0x13) or sp == 0x1D  # ITOF, ABS (FTOI: integer bits)
        for c in lanes_of(lanes):
            writes[(reg, c)] = normal
    if p.uu.acc_write:
        for c in lanes_of(p.uu.acc_write):
            KNOWN.add(('acc', c))
    if p.ibit:
        KNOWN.add('i')
    else:
        lreg, llanes = p.lu.vf_write
        if lreg:
            lo = p.lower
            sp = lower_special(lo) if ((lo >> 25) & 0x7F) == 0x40 else None
            vfs = FS(lo)
            for c in lanes_of(llanes):
                if sp == 0x30:      # MOVE: the source lane's state
                    state = known_vf(vfs, c)
                elif sp == 0x31:    # MR32: x<-y, y<-z, z<-w, w<-x
                    state = known_vf(vfs, (c + 1) % 4)
                else:
                    state = False
                if (lreg, c) in writes:
                    state = False   # both halves write it: no claim
                writes[(lreg, c)] = state
    if p.shadow:
        for c in range(4):
            writes[(p.shadow, c)] = False
    for key, normal in writes.items():
        if normal:
            KNOWN.add(key)
        else:
            KNOWN.discard(key)


def lower_op(p):
    return None if p.ibit else (p.lower >> 25) & 0x7F


def reads_status(blk):
    return any(lower_op(p) in STATUS_READS for p in blk.pairs)


def mac_needed(blk, fmac_pairs):
    """FMAC pairs whose MAC flags a reader in the block or the next block can see."""
    needed = set()

    def seen_at(k):
        before = [j for j in fmac_pairs if j <= k - FMAC_LATENCY]
        if before:
            needed.add(before[-1])
        needed.update(j for j in fmac_pairs if k - FMAC_LATENCY < j < k)
    for k, p in enumerate(blk.pairs):
        if lower_op(p) in MAC_READS:
            seen_at(k)
    seen_at(blk.n)
    return needed


def emit_upper(e, p):
    """Upper instruction semantics (execUpper). Returns True if vf0 is written."""
    up = p.upper
    op = up & 0x3F
    dest, fs, ft, fd = DEST(up), FS(up), FT(up), FD(up)
    if op == 0x3F and ((up >> 6) & 0x1F) == 0x0B:
        return False  # NOP

    def vs(c): return f's.vf[{fs}][{c}]' if known_vf(fs, c) else f'A::N(s.vf[{fs}][{c}])'
    def vt(c): return f's.vf[{ft}][{c}]' if known_vf(ft, c) else f'A::N(s.vf[{ft}][{c}])'
    def ac(c): return f's.acc[{c}]' if known_acc(c) else f'A::N(s.acc[{c}])'

    special = op >= 0x3C
    sp = upper_special(up) if special else None
    code = sp if special else op

    # Kind of operation, second operand, destination.
    if special and code in (0x2F, 0x30):
        return False
    if special and code == 0x1F:
        e(f'A::clip(vu, {fs}, {ft});', 3)
        return False

    if dest == 0:
        return False  # no lanes: no result, no flags (applyDest / queueFmacFlagsFast)

    lanes = lanes_of(dest)
    # Non-flag operations.
    if special and 0x10 <= code <= 0x13:  # ITOF
        scale = {0x10: None, 0x11: '16.0f', 0x12: '4096.0f', 0x13: '32768.0f'}[code]
        e('{', 3)
        e('float r[4] = {0.0f, 0.0f, 0.0f, 0.0f};', 4)
        for c in lanes:
            conv = f'static_cast<float>(A::bitsI(s.vf[{fs}][{c}]))'
            e(f'r[{c}] = {conv}{" / " + scale if scale else ""};', 4)
        e(f'A::applyDest<{hx(dest)}>(s.vf[{ft}], r);', 4)
        e('}', 3)
        return ft == 0
    if special and 0x14 <= code <= 0x17:  # FTOI
        scale = {0x14: '1.0f', 0x15: '16.0f', 0x16: '4096.0f', 0x17: '32768.0f'}[code]
        e('{', 3)
        e('float r[4] = {0.0f, 0.0f, 0.0f, 0.0f};', 4)
        for c in lanes:
            e(f'r[{c}] = A::fromBits(static_cast<uint32_t>(A::ftoi({vs(c)}, {scale})));', 4)
        e(f'A::applyDest<{hx(dest)}>(s.vf[{ft}], r);', 4)
        e('}', 3)
        return ft == 0
    if special and code == 0x1D:  # ABS
        e('{', 3)
        e('float r[4] = {0.0f, 0.0f, 0.0f, 0.0f};', 4)
        for c in lanes:
            e(f'r[{c}] = std::fabs({vs(c)});', 4)
        e(f'A::applyDest<{hx(dest)}>(s.vf[{ft}], r);', 4)
        e('}', 3)
        return ft == 0
    if not special and (0x10 <= op <= 0x17 or op in (0x1D, 0x1F, 0x2B, 0x2F)):  # MAX / MINI
        is_max = 0x10 <= op <= 0x13 or op in (0x1D, 0x2B)
        cmp = '>' if is_max else '<'
        e('{', 3)
        e('float r[4] = {0.0f, 0.0f, 0.0f, 0.0f};', 4)
        if op <= 0x17:
            e(f'const float b = {vt(op & 3)};', 4)
            other = lambda c: 'b'
        elif op in (0x1D, 0x1F):
            e(f'const float ii = {"s.i" if known_i() else "A::N(s.i)"};', 4)
            other = lambda c: 'ii'
        else:
            other = vt
        for c in lanes:
            e(f'{{ const float x = {vs(c)}; const float y = {other(c)}; r[{c}] = (x {cmp} y) ? x : y; }}', 4)
        e(f'A::applyDest<{hx(dest)}>(s.vf[{fd}], r);', 4)
        e('}', 3)
        return fd == 0

    # FMAC operations with flags.
    # (form, operand): form in add, sub, madd, msub, mul, opmsub, opmula
    if not special:
        dst = f's.vf[{fd}]'
        writes_vf0 = fd == 0
        if op <= 0x03: form, opnd = 'add', 'bc'
        elif op <= 0x07: form, opnd = 'sub', 'bc'
        elif op <= 0x0B: form, opnd = 'madd', 'bc'
        elif op <= 0x0F: form, opnd = 'msub', 'bc'
        elif 0x18 <= op <= 0x1B: form, opnd = 'mul', 'bc'
        else:
            form, opnd = {0x1C: ('mul', 'q'), 0x1E: ('mul', 'i'), 0x20: ('add', 'q'), 0x21: ('madd', 'q'),
                          0x22: ('add', 'i'), 0x23: ('madd', 'i'), 0x24: ('sub', 'q'), 0x25: ('msub', 'q'),
                          0x26: ('sub', 'i'), 0x27: ('msub', 'i'), 0x28: ('add', 'vt'), 0x29: ('madd', 'vt'),
                          0x2A: ('mul', 'vt'), 0x2C: ('sub', 'vt'), 0x2D: ('msub', 'vt'),
                          0x2E: ('opmsub', 'vt')}[op]
        bc = op & 3
        product_sum = op in PRODUCT_SUM
    else:
        dst = 's.acc'
        writes_vf0 = False
        if code <= 0x03: form, opnd = 'add', 'bc'
        elif code <= 0x07: form, opnd = 'sub', 'bc'
        elif code <= 0x0B: form, opnd = 'madd', 'bc'
        elif code <= 0x0F: form, opnd = 'msub', 'bc'
        elif 0x18 <= code <= 0x1B: form, opnd = 'mul', 'bc'
        else:
            form, opnd = {0x1C: ('mul', 'q'), 0x1E: ('mul', 'i'), 0x20: ('add', 'q'), 0x21: ('madd', 'q'),
                          0x22: ('add', 'i'), 0x23: ('madd', 'i'), 0x24: ('sub', 'q'), 0x25: ('msub', 'q'),
                          0x26: ('sub', 'i'), 0x27: ('msub', 'i'), 0x28: ('add', 'vt'), 0x29: ('madd', 'vt'),
                          0x2A: ('mul', 'vt'), 0x2C: ('sub', 'vt'), 0x2D: ('msub', 'vt'),
                          0x2E: ('opmula', 'vt')}[code]
        bc = code & 3
        product_sum = (0x08 <= code <= 0x0F) or code in (0x21, 0x23, 0x25, 0x27, 0x29, 0x2D)

    if form in ('add', 'sub', 'mul', 'madd', 'msub'):
        # Four lanes at once (NEON); any lane that needs the exact flag path,
        # or an exact product for the sticky flags, falls back to the scalar
        # code below, which repeats the whole instruction exactly.
        e('{', 3)
        # Lanes outside Dest never reach a result, a flag or the exact path:
        # an operand needs no normalising when its Dest lanes are known.
        def vec(reg):
            if all(known_vf(reg, c) for c in lanes):
                return f'A::load4(s.vf[{reg}])'
            return f'A::N4(A::load4(s.vf[{reg}]))'
        e(f'const A::F4 x4 = {vec(fs)};', 4)
        if opnd == 'bc':
            y = f's.vf[{ft}][{bc}]' if known_vf(ft, bc) else f'A::N(s.vf[{ft}][{bc}])'
            e(f'const A::F4 y4 = A::dup4({y});', 4)
        elif opnd == 'q':
            e('const A::F4 y4 = A::dup4(A::N(s.q));', 4)
        elif opnd == 'i':
            e(f'const A::F4 y4 = A::dup4({"s.i" if known_i() else "A::N(s.i)"});', 4)
        else:
            e(f'const A::F4 y4 = {vec(ft)};', 4)
        if form in ('madd', 'msub'):
            acc4 = 'A::load4(s.acc)' if all(known_acc(c) for c in lanes) else 'A::N4(A::load4(s.acc))'
            e(f'const A::F4 a4 = {acc4};', 4)
        r4 = {'add': 'A::add4(x4, y4)', 'sub': 'A::sub4(x4, y4)', 'mul': 'A::mul4(x4, y4)',
              'madd': 'A::madd4(a4, x4, y4)', 'msub': 'A::msub4(a4, x4, y4)'}[form]
        e(f'const A::F4 r4 = {r4};', 4)
        if FLAGLESS:
            cond = f'A::plain4<{hx(dest)}>(r4)'
            if product_sum:
                cond += f' && A::prodRange4<{hx(dest)}>(x4, y4)'
        else:
            e('uint32_t mac4 = 0u, status4 = 0u, sticky4 = 0u;', 4)
            zero_rule = 1 if form in ('add', 'sub') else 2
            cond = f'A::flags4<{hx(dest)}, {zero_rule}>(r4, x4, y4, mac4, status4)'
            if product_sum:
                cond += f' && A::sticky4<{hx(dest)}>(x4, y4, sticky4)'
        e(f'if ({cond})', 4)
        e('{', 4)
        e(f'A::store4<{hx(dest)}>({dst}, r4);', 5)
        e('}', 4)
        e('else', 4)
        e('{', 4)
        # The exact scalar path is rare: out of line, so the hot code stays
        # small. It returns the flags, so the block's flag locals are never
        # captured by reference and can stay in registers.
        if FLAGLESS:
            e('(void)A::coldValue([&]() __attribute__((always_inline)) -> A::FmacFlags', 5)
        else:
            e('const A::FmacFlags f = A::coldValue([&]() __attribute__((always_inline)) -> A::FmacFlags', 5)
        sub = Emitter()
        vector_done = True
    else:
        sub = e
        vector_done = False
    out = sub
    out('{', 3)
    out('float r[4] = {0.0f, 0.0f, 0.0f, 0.0f};', 4)
    if opnd == 'bc':
        out(f'const float b = {vt(bc)};', 4)
        second = lambda c: 'b'
    elif opnd == 'q':
        out('const float qq = A::N(s.q);', 4)
        second = lambda c: 'qq'
    elif opnd == 'i':
        out(f'const float ii = {"s.i" if known_i() else "A::N(s.i)"};', 4)
        second = lambda c: 'ii'
    else:
        second = vt
    cross_l = [1, 2, 0, 3]
    cross_r = [2, 0, 1, 3]
    # Each lane's float result, and (in a lambda the flag code calls only for
    # a lane that comes out zero, denormal, infinite or at FLT_MAX) its exact
    # value in double: calculateFmacExactResult computes the same sums in
    # long double, which is double on this target.
    def d(x):
        return f'static_cast<double>({x})'
    exact = {}
    if form in ('opmsub', 'opmula'):
        for c in lanes:
            if c == 3:
                out('r[3] = 0.0f;', 4)
                exact[3] = '0.0'
            elif form == 'opmsub':
                out(f'r[{c}] = {ac(c)} - {vs(cross_l[c])} * {vt(cross_r[c])};', 4)
                exact[c] = f'{d(ac(c))} - {d(vs(cross_l[c]))} * {d(vt(cross_r[c]))}'
            else:
                out(f'r[{c}] = {vs(cross_l[c])} * {vt(cross_r[c])};', 4)
                exact[c] = f'{d(vs(cross_l[c]))} * {d(vt(cross_r[c]))}'
    else:
        for c in lanes:
            x, y = vs(c), second(c)
            expr = {'add': f'{x} + {y}', 'sub': f'{x} - {y}', 'mul': f'{x} * {y}',
                    'madd': f'{ac(c)} + {x} * {y}', 'msub': f'{ac(c)} - {x} * {y}'}[form]
            out(f'r[{c}] = {expr};', 4)
            exact[c] = {'add': f'{d(x)} + {d(y)}', 'sub': f'{d(x)} - {d(y)}', 'mul': f'{d(x)} * {d(y)}',
                        'madd': f'{d(ac(c))} + {d(x)} * {d(y)}', 'msub': f'{d(ac(c))} - {d(x)} * {d(y)}'}[form]
    out('const auto ex = [&](uint32_t c) -> double', 4)
    out('{', 4)
    out('switch (c)', 5)
    out('{', 5)
    for c in lanes:
        out(f'case {c}: return {exact[c]};', 5)
    out('default: return 0.0;', 5)
    out('}', 5)
    out('};', 4)
    sticky = '0u'
    if product_sum and not FLAGLESS:
        left, right = [], []
        for c in range(4):
            if c in lanes:
                if form == 'opmsub':
                    left.append(vs(cross_l[c]))
                    right.append(vt(cross_r[c]))
                else:
                    left.append(vs(c))
                    right.append(second(c))
            else:
                left.append('0.0f')
                right.append('0.0f')
        out(f'const float pl[4] = {{{", ".join(left)}}};', 4)
        out(f'const float pr[4] = {{{", ".join(right)}}};', 4)
        sticky = f'A::prodSticky<{hx(dest)}>(vu, pl, pr)'
    if vector_done:
        out(f'return A::fmacOutFlags<{hx(dest)}>({dst}, r, ex, {sticky});', 4)
    elif FLAGLESS:
        out(f'(void)A::fmacOutFlags<{hx(dest)}>({dst}, r, ex, 0u);', 4)
    else:
        out(f'const A::FmacFlags f = A::fmacOutFlags<{hx(dest)}>({dst}, r, ex, {sticky});', 4)
        out(f'fm{p.k} = f.mac; fs{p.k} = f.status; fk{p.k} = f.sticky;', 4)
    out('}', 3)
    p.fmac = not FLAGLESS
    if vector_done:
        e.lines.extend(['        ' + line for line in sub.lines])
        e(');', 5)
        if not FLAGLESS:
            e('mac4 = f.mac; status4 = f.status; sticky4 = f.sticky;', 5)
        e('}', 4)
        if not FLAGLESS:
            e(f'fm{p.k} = mac4; fs{p.k} = status4; fk{p.k} = sticky4;', 4)
        e('}', 3)
    return writes_vf0


def emit_lower(e, p):
    """Lower instruction semantics (execLower), branches excluded."""
    lo = p.lower
    if lo == 0 or lo == 0x8000033C:
        return False
    op = (lo >> 25) & 0x7F
    vft, vfs = FT(lo), FS(lo)
    vit, vis, vid = VIT(lo), VIS(lo), VID(lo)
    dest = DEST(lo)
    imm = IMM11(lo)
    comp = 0 if dest & 8 else 1 if dest & 4 else 2 if dest & 2 else 3
    imm12 = (((lo >> 21) & 1) << 11) | (lo & 0x7FF)

    def addr_imm(base):
        return f'(static_cast<uint32_t>(s.vi[{base}] + ({imm})) * 16u) & {hx(DATA_MASK)}'

    def addr_reg(base):
        return f'(static_cast<uint32_t>(static_cast<uint16_t>(s.vi[{base}])) * 16u) & {hx(DATA_MASK)}'

    # Lazy flags (ps2_vu1_aot.h): instructions that read MAC, status or clip
    # flags first apply the flag entries whose latency has passed.
    if op in (0x10, 0x12, 0x13, 0x14, 0x16, 0x17, 0x18, 0x1A, 0x1B, 0x1C):
        e('A::popReadyFlags(vu);', 3)

    def load_vf(target, addr):
        if target == 0 or dest == 0:
            return
        e(f'{{ float t[4]; std::memcpy(t, mem + ({addr}), 16); A::applyDest<{hx(dest)}>(s.vf[{target}], t); }}', 3)

    if op == 0x00:
        load_vf(vft, addr_imm(vis))
    elif op == 0x01:
        e(f'A::storeVf(vu, {addr_imm(vit)}, s.vf[{vfs}], {hx(dest)});', 3)
    elif op == 0x04:
        if vit:
            e(f'{{ uint32_t v; std::memcpy(&v, mem + ({addr_imm(vis)}) + {comp * 4}u, 4); '
              f's.vi[{vit}] = static_cast<int32_t>(static_cast<int16_t>(v & 0xFFFFu)); }}', 3)
    elif op == 0x05:
        e(f'A::storeVi(vu, {addr_imm(vis)}, s.vi[{vit}], {hx(dest)});', 3)
    elif op in (0x08, 0x09):
        imm15 = (lo & 0x7FF) | ((lo >> 10) & 0x7800)
        if vit:
            sign = '+' if op == 0x08 else '-'
            e(f's.vi[{vit}] = static_cast<int16_t>(s.vi[{vis}] {sign} {imm15});', 3)
    elif op == 0x10:
        e(f's.vi[1] = ((s.clip & 0xFFFFFFu) == {hx(lo & 0xFFFFFF)}) ? 1 : 0;', 3)
    elif op == 0x11:
        e(f'vu.queueFcset({hx(lo & 0xFFFFFF)});', 3)
    elif op == 0x12:
        e(f's.vi[1] = ((s.clip & {hx(lo & 0xFFFFFF)}) != 0u) ? 1 : 0;', 3)
    elif op == 0x13:
        e(f's.vi[1] = ((s.clip | {hx(lo & 0xFFFFFF)}) == 0xFFFFFFu) ? 1 : 0;', 3)
    elif op == 0x14:
        if vit:
            e(f's.vi[{vit}] = ((s.status & 0xFFFu) == {hx(imm12)}) ? 1 : 0;', 3)
    elif op == 0x15:
        e(f'vu.queueFsset(static_cast<uint16_t>({hx(imm12)}));', 3)
    elif op == 0x16:
        if vit:
            e(f's.vi[{vit}] = static_cast<int32_t>((s.status & 0xFFFu) & {hx(imm12)});', 3)
    elif op == 0x17:
        if vit:
            e(f's.vi[{vit}] = static_cast<int32_t>((s.status & 0xFFFu) | {hx(imm12)});', 3)
    elif op == 0x18:
        if vit:
            e(f's.vi[{vit}] = ((s.mac & 0xFFFFu) == static_cast<uint32_t>(static_cast<uint16_t>(s.vi[{vis}]))) ? 1 : 0;', 3)
    elif op == 0x1A:
        if vit:
            e(f's.vi[{vit}] = static_cast<int32_t>(s.mac & static_cast<uint32_t>(static_cast<uint16_t>(s.vi[{vis}])));', 3)
    elif op == 0x1B:
        if vit:
            e(f's.vi[{vit}] = static_cast<int32_t>(s.mac | static_cast<uint32_t>(static_cast<uint16_t>(s.vi[{vis}])));', 3)
    elif op == 0x1C:
        if vit:
            e(f's.vi[{vit}] = static_cast<int32_t>(s.clip & 0x0FFFu);', 3)
    elif op == 0x40:
        direct = lo & 0x3F
        if direct in (0x30, 0x31):
            if vid:
                sign = '+' if direct == 0x30 else '-'
                e(f's.vi[{vid}] = static_cast<int16_t>(s.vi[{vis}] {sign} s.vi[{vit}]);', 3)
        elif direct == 0x32:
            imm5 = (lo >> 6) & 0x1F
            if imm5 & 0x10:
                imm5 -= 0x20
            if vit:
                e(f's.vi[{vit}] = static_cast<int16_t>(s.vi[{vis}] + ({imm5}));', 3)
        elif direct in (0x34, 0x35):
            if vid:
                o = '&' if direct == 0x34 else '|'
                e(f's.vi[{vid}] = s.vi[{vis}] {o} s.vi[{vit}];', 3)
        else:
            sp = lower_special(lo)
            if sp == 0x30:
                if vft and dest:
                    e(f'{{ float t[4]; std::memcpy(t, s.vf[{vfs}], 16); A::applyDest<{hx(dest)}>(s.vf[{vft}], t); }}', 3)
            elif sp == 0x31:
                if vft and dest:
                    e(f'{{ const float t[4] = {{s.vf[{vfs}][1], s.vf[{vfs}][2], s.vf[{vfs}][3], s.vf[{vfs}][0]}}; '
                      f'A::applyDest<{hx(dest)}>(s.vf[{vft}], t); }}', 3)
            elif sp == 0x34:
                load_vf(vft, addr_reg(vis))
                if vis:
                    e(f's.vi[{vis}] = static_cast<int16_t>(s.vi[{vis}] + 1);', 3)
            elif sp == 0x35:
                e(f'A::storeVf(vu, {addr_reg(vit)}, s.vf[{vfs}], {hx(dest)});', 3)
                if vit:
                    e(f's.vi[{vit}] = static_cast<int16_t>(s.vi[{vit}] + 1);', 3)
            elif sp == 0x36:
                if vis:
                    e(f's.vi[{vis}] = static_cast<int16_t>(s.vi[{vis}] - 1);', 3)
                load_vf(vft, addr_reg(vis))
            elif sp == 0x37:
                if vit:
                    e(f's.vi[{vit}] = static_cast<int16_t>(s.vi[{vit}] - 1);', 3)
                e(f'A::storeVf(vu, {addr_reg(vit)}, s.vf[{vfs}], {hx(dest)});', 3)
            elif sp == 0x38:
                e(f'A::div(vu, s.vf[{vfs}][{(lo >> 21) & 3}], s.vf[{vft}][{(lo >> 23) & 3}]);', 3)
            elif sp == 0x39:
                e(f'A::sqrt(vu, s.vf[{vft}][{(lo >> 23) & 3}]);', 3)
            elif sp == 0x3A:
                e(f'A::rsqrt(vu, s.vf[{vfs}][{(lo >> 21) & 3}], s.vf[{vft}][{(lo >> 23) & 3}]);', 3)
            elif sp == 0x3B:
                pass  # WAITQ: the stall did the work
            elif sp == 0x3C:
                if vit:
                    e(f's.vi[{vit}] = static_cast<int32_t>(static_cast<int16_t>(A::bits(s.vf[{vfs}][{(lo >> 21) & 3}]) & 0xFFFFu));', 3)
            elif sp == 0x3D:
                if vft and dest:
                    e(f'{{ const float v = A::fromBits(static_cast<uint32_t>(static_cast<int32_t>(static_cast<int16_t>(s.vi[{vis}] & 0xFFFF)))); '
                      f'const float t[4] = {{v, v, v, v}}; A::applyDest<{hx(dest)}>(s.vf[{vft}], t); }}', 3)
            elif sp == 0x3E:
                if vit:
                    e(f'{{ uint32_t v; std::memcpy(&v, mem + ({addr_reg(vis)}) + {comp * 4}u, 4); '
                      f's.vi[{vit}] = static_cast<int32_t>(static_cast<int16_t>(v & 0xFFFFu)); }}', 3)
            elif sp == 0x3F:
                e(f'A::storeVi(vu, {addr_reg(vis)}, s.vi[{vit}], {hx(dest)});', 3)
            elif sp == 0x64:
                if vft and dest:
                    e(f'{{ const float t[4] = {{s.p, s.p, s.p, s.p}}; A::applyDest<{hx(dest)}>(s.vf[{vft}], t); }}', 3)
            elif sp == 0x68:
                if vit:
                    e(f's.vi[{vit}] = static_cast<int32_t>(s.top & 0x3FFu);', 3)
            elif sp == 0x69:
                if vit:
                    e(f's.vi[{vit}] = static_cast<int32_t>(s.itop & 0x3FFu);', 3)
            elif sp == 0x6C:
                e(f'vu.startXgkick(static_cast<uint32_t>(static_cast<uint16_t>(s.vi[{vis}])));', 3)
            elif sp == 0x7B:
                pass  # WAITP
            else:
                # RNEXT/RGET/RINIT/RXOR, EFU: the interpreter's own code.
                e('A::popReadyFlags(vu);', 3)
                e('A::xgCatchUp(vu, xg, vu.m_cycle);', 3)
                e('vu.m_state.cycles = vu.m_cycle;', 3)
                e(f'A::lowerSlow(vu, {hx(lo)}, {hx(p.upper)});', 3)
                return True  # may write vf0 (reset afterwards, as each pair does)
    else:
        raise ValueError(f'unexpected lower op {op:#x}')
    return False


# Results written before a block are ready by its pair 3: the pair before the
# block issued at least one cycle before it, register results take at most
# 4 cycles (VF 4, VI 1 or 4; ACC 1), and every pair takes at least a cycle.
PRE_BLOCK_READY_PAIR = 3


def emit_stall(e, p, k, vf_writer, vi_writer):
    """calculatePairReadyCycle, minus the reads that cannot stall.

    vf_writer[(reg, lane)] / vi_writer[reg] = (pair, latency) of the latest
    write earlier in this block. A result written at pair j with latency L is
    ready from pair j + L on; one written before the block from pair 3 on. ACC
    results (latency 1) are always ready for the next pair. Those checks are
    left out; the rest read the ready times as the interpreter does."""
    reads = []
    vf_groups = {}   # register -> lanes that may still be pending
    for usage in (p.uu, p.lu):
        for reg, lanes in usage.vf_read:
            if reg == 0:
                continue
            need = 0
            for c in lanes_of(lanes):
                w = vf_writer.get((reg, c))
                if (w is None and k < PRE_BLOCK_READY_PAIR) or (w is not None and k - w[0] < w[1]):
                    need |= LANE(c)
            if need:
                vf_groups[reg] = vf_groups.get(reg, 0) | need
    m = p.lu.vi_read & 0xFFFE
    for r in range(16):
        if m & (1 << r):
            w = vi_writer.get(r)
            if (w is None and k < PRE_BLOCK_READY_PAIR) or (w is not None and k - w[0] < w[1]):
                reads.append(f'vu.m_viReady[{r}]')
    dyn = []
    if p.lu.pipeline == 'fdiv':
        dyn.append('d = A::waitFdiv(vu, d);')
    if p.lu.pipeline == 'efu':
        dyn.append('d = A::waitEfuResource(vu, d);')
    if p.lu.wait_p:
        dyn.append('d = A::waitP(vu, d);')
    if p.lu.pipeline == 'xgkick':
        dyn.append('d = A::waitXgkick(vu, d);')
    if not reads and not dyn and not vf_groups:
        return
    e('{', 3)
    e('uint64_t r = vu.m_cycle;', 4)
    # m_vfReadyMax bounds every lane of a register (all VF writes have the
    # same latency), so one load usually shows no lane can stall.
    for reg, lanes in vf_groups.items():
        lane_reads = ' '.join(f'r = std::max(r, vu.m_vfReady[{reg}][{c}]);' for c in lanes_of(lanes))
        e(f'if (vu.m_vfReadyMax[{reg}] > r) {{ {lane_reads} }}', 4)
    for x in reads:
        e(f'r = std::max(r, {x});', 4)
    if dyn:
        e('for (;;)', 4)
        e('{', 4)
        if p.lu.pipeline == 'xgkick':
            e('A::xgCatchUp(vu, xg, vu.m_cycle);', 5)  # waitXgkick reads the kick's state
        e('uint64_t d = r;', 5)
        for x in dyn:
            e(x, 5)
        e('if (d <= vu.m_cycle)', 5)
        e('break;', 6)
        e('A::stallTo(vu, xg, d);', 5)
        e('}', 4)
    else:
        e('if (r > vu.m_cycle)', 4)
        e('A::stallTo(vu, xg, r);', 5)
    e('}', 3)


def vf_reads_lanes(p, reg):
    lanes = 0
    for usage in (p.uu, p.lu):
        lanes |= usage.vf_read_lanes(reg)
    return lanes


def emit_marks(e, blk, k, vf_writer, vi_writer):
    """Ready times of this pair's results, and the block's own record of them.

    A VF ready time is stored only where something can still wait for it: a
    read in the next three pairs of this block, or the block ending before
    the result is ready (later blocks and the interpreter read the arrays).
    All VF writes take 4 cycles, so a skipped store leaves an earlier, already
    passed ready time, which waits for nothing either. VI writes (1 or 4
    cycles) are always stored; ACC results (1 cycle) are ready for the next
    pair and at the end of the block, so they need none."""
    p = blk.pairs[k]
    n = blk.n
    writes = []
    lw = p.lu.vf_write
    if lw[0] and p.suppressed != lw[0]:
        writes.append((lw[0], lw[1], p.lu.vf_latency or p.lu.latency))
    uw = p.uu.vf_write
    if uw[0]:
        writes.append((uw[0], uw[1], p.uu.vf_latency or p.uu.latency))
    for reg, lanes, lat in writes:
        needed = n - k < lat
        for q in range(k + 1, min(n, k + lat)):
            if vf_reads_lanes(blk.pairs[q], reg) & lanes:
                needed = True
        if needed:
            for c in lanes_of(lanes):
                e(f'vu.m_vfReady[{reg}][{c}] = vu.m_cycle + {lat}u;', 3)
            e(f'vu.m_vfReadyMax[{reg}] = std::max(vu.m_vfReadyMax[{reg}], vu.m_cycle + {lat}u);', 3)
        for c in lanes_of(lanes):
            vf_writer[(reg, c)] = (k, lat)
    m = p.lu.vi_write & 0xFFFE
    if m:
        lat = p.lu.vi_latency or p.lu.latency
        for r in range(16):
            if m & (1 << r):
                e(f'vu.m_viReady[{r}] = vu.m_cycle + {lat}u;', 3)
                vi_writer[r] = (k, lat)


def emit_branch(e, blk, k):
    """The branch pair's lower instruction: sets tk (taken) and tg (target)."""
    p = blk.pairs[k]
    lo = p.lower
    op = (lo >> 25) & 0x7F
    vit, vis = VIT(lo), VIS(lo)
    target = (p.pc + 8 + IMM11(lo) * 8) & 0x3FFF
    link = (p.pc + 16) // 8
    prev = blk.pairs[k - 1] if k > 0 else None

    def bv(reg):
        if reg == 0:
            return '0'
        if k == 0:
            return f'A::branchVi(vu, {reg})'
        if prev.backup_reg == reg:
            return 'ov'
        return f's.vi[{reg}]'

    if op == 0x20:
        e(f'tk = true; tg = {hx(target)};', 3)
    elif op == 0x21:
        if vit:
            e(f's.vi[{vit}] = {link};', 3)
        e(f'tk = true; tg = {hx(target)};', 3)
    elif op in (0x24, 0x25):
        e(f'tg = (static_cast<uint32_t>(static_cast<uint16_t>({bv(vis)})) * 8u) & 0x3FFFu;', 3)
        e('if (g_vu1AotCapture) vu1AotCaptureJump(tg);', 3)
        if op == 0x25 and vit:
            e(f's.vi[{vit}] = {link};', 3)
        e('tk = true;', 3)
    else:
        cond = {0x28: f'static_cast<int16_t>({bv(vis)}) == static_cast<int16_t>({bv(vit)})',
                0x29: f'static_cast<int16_t>({bv(vis)}) != static_cast<int16_t>({bv(vit)})',
                0x2C: f'static_cast<int16_t>({bv(vis)}) < 0',
                0x2D: f'static_cast<int16_t>({bv(vis)}) > 0',
                0x2E: f'static_cast<int16_t>({bv(vis)}) <= 0',
                0x2F: f'static_cast<int16_t>({bv(vis)}) >= 0'}[op]
        e(f'tk = {cond}; tg = {hx(target)};', 3)


def emit_pair_ops(e, blk, k):
    """The pair's upper and lower operations. Returns True if vf0 was written."""
    p = blk.pairs[k]
    n = blk.n
    vf0 = False
    branch_here = blk.kind == 'branch' and k == n - 2
    if p.ibit:
        vf0 |= emit_upper(e, p)
        e(f's.i = A::fromBits({hx(norm_bits(p.lower))});', 3)
    elif p.shadow:
        r = p.shadow
        e('{', 3)
        e(f'float oldVf[4], upperVf[4];', 4)
        e(f'std::memcpy(oldVf, s.vf[{r}], 16);', 4)
        sub = Emitter()
        vf0 |= emit_upper(sub, p)
        e.lines.extend(['    ' + line for line in sub.lines])
        e(f'std::memcpy(upperVf, s.vf[{r}], 16);', 4)
        e(f'std::memcpy(s.vf[{r}], oldVf, 16);', 4)
        sub = Emitter()
        if branch_here:
            emit_branch(sub, blk, k)
        else:
            vf0 |= emit_lower(sub, p)
        e.lines.extend(['    ' + line for line in sub.lines])
        e(f'std::memcpy(s.vf[{r}], upperVf, 16);', 4)
        e('}', 3)
    else:
        vf0 |= emit_upper(e, p)
        if branch_here:
            emit_branch(e, blk, k)
        else:
            vf0 |= emit_lower(e, p)
    return vf0


# Translated blocks keep FMAC flags in locals (fmK/fsK/fkK: MAC, status,
# sticky of the FMAC op in pair K, fcK its cycle) instead of queueing an
# entry per op. An entry issued four or more pairs ago is certainly visible
# (FMAC latency 4, at least a cycle per pair): those are folded into
# am/acur/astk (last MAC, last status bits, every entry's sticky bits),
# which is what popReadyFlags would leave after applying them in order.
# Only where something can see the flags - a flag read, an op that queues
# its own flag entry (CLIP, FCSET, FSSET, the interpreter's lower ops) and
# the end of the block - the folded state is written and the newer entries
# are queued with their own cycles, so the queue and flags end up exactly as
# the interpreter leaves them. When anything is folded, every queued entry
# is older than four pairs too, so popReadyFlags empties the queue first.
FLUSH_MARKS = ('A::popReadyFlags', 'queueFcset', 'queueFsset', 'A::clip(', 'lowerSlow')


def emit_block(e, blk, name):
    global KNOWN, FLAGLESS, MAC_NEEDED
    n = blk.n
    # Pre-pass: which pairs have FMAC flags and which observe or queue flags.
    KNOWN = None
    FLAGLESS = False
    for k, p in enumerate(blk.pairs):
        p.k = k
        p.fmac = False
        scratch = Emitter()
        emit_pair_ops(scratch, blk, k)
        text = '\n'.join(scratch.lines)
        p.flush = any(mark in text for mark in FLUSH_MARKS)
    fmac_pairs = [k for k, p in enumerate(blk.pairs) if p.fmac]
    MAC_NEEDED = mac_needed(blk, fmac_pairs) if LEAN else set(fmac_pairs)
    fmac_pairs = [k for k in fmac_pairs if k in MAC_NEEDED]

    e(f'uint32_t Vu1AotPart<PART>::{name}(VU1Interpreter &vu)', 0)
    e('{', 0)
    e('using A = Vu1Aot;', 1)
    e('VU1State &s = vu.m_state;', 1)
    e('uint8_t *const mem = vu.m_activeVuData;', 1)
    e('(void)mem;', 1)
    e('bool tk = false;', 1)
    e('uint32_t tg = 0u;', 1)
    e('int32_t ov = 0;', 1)
    e('(void)tk; (void)tg; (void)ov;', 1)
    e('uint64_t xg = vu.m_cycle;  // PATH1 advanced through this cycle (A::xgCatchUp)', 1)
    for k in fmac_pairs:
        e(f'uint32_t fm{k} = 0u, fs{k} = 0u, fk{k} = 0u; uint64_t fc{k} = 0u;', 1)
    if fmac_pairs:
        e('uint32_t am = 0u, acur = 0u, astk = 0u;', 1)
        e('(void)am; (void)acur; (void)astk;', 1)

    pending = []      # FMAC pairs whose flags are neither folded nor queued
    folded = [False]

    def fold(upto):
        while pending and pending[0] <= upto:
            j = pending.pop(0)
            e(f'am = fm{j}; acur = fs{j}; astk |= fs{j} | fk{j};', 3)
            folded[0] = True

    def flush(indent):
        if folded[0]:
            e('A::popReadyFlags(vu);', indent)
            e('A::applyFoldedFmacFlags(vu, am, acur, astk); astk = 0u;', indent)
            folded[0] = False
        for j in pending:
            e(f'A::pushFmacFlagsAt(vu, fm{j}, fs{j}, fk{j}, fc{j});', indent)
        pending.clear()

    vf_writer = {}
    vi_writer = {}
    KNOWN = set()
    for k, p in enumerate(blk.pairs):
        e(f'// {p.pc:04x}: {p.upper:08x} {p.lower:08x}', 1)
        e('{', 2)
        fold(k - FMAC_LATENCY)
        emit_stall(e, p, k, vf_writer, vi_writer)
        if p.flush:
            flush(3)
        # Old value of a VI register written here, for a branch in the next
        # pair or for the backup state left at the end of the block.
        if p.backup_reg and (k == n - 1 or (blk.pairs[k + 1].is_branch if k + 1 < n else False)):
            e(f'ov = s.vi[{p.backup_reg}];', 3)
        before = len(e.lines)
        FLAGLESS = LEAN and k not in MAC_NEEDED
        vf0 = emit_pair_ops(e, blk, k)
        FLAGLESS = False
        update_known(p, '\n'.join(e.lines[before:]))
        if p.fmac:
            e(f'fc{k} = vu.m_cycle;', 3)
            pending.append(k)
        emit_marks(e, blk, k, vf_writer, vi_writer)
        if vf0:
            e('s.vf[0][0] = 0.0f; s.vf[0][1] = 0.0f; s.vf[0][2] = 0.0f; s.vf[0][3] = 1.0f;', 3)
        if blk.kind == 'ebit' and k == n - 2:
            e('s.ebit = true;', 3)
        e('A::step(vu, xg);', 3)
        e('}', 2)
    KNOWN = None
    fold(n - FMAC_LATENCY)
    flush(1)
    last = blk.pairs[-1]
    if last.backup_reg:
        e(f'vu.m_viBranchBackupValid = true;', 1)
        e(f'vu.m_viBranchBackupReg = {last.backup_reg};', 1)
        e('vu.m_viBranchBackupValue = ov;', 1)
    else:
        e('vu.m_viBranchBackupValid = false;', 1)
    e('A::xgCatchUp(vu, xg, vu.m_cycle);', 1)
    e('vu.m_state.cycles = vu.m_cycle;', 1)
    e('A::blockEnd(vu);', 1)
    if blk.kind == 'branch':
        bop = (blk.pairs[-2].lower >> 25) & 0x7F
        if bop in (0x20, 0x21, 0x24, 0x25):
            e('s.pc = tg;', 1)
        else:
            e(f's.pc = tk ? tg : {hx(blk.fallthrough)};', 1)
        e('return A::kContinue;', 1)
    elif blk.kind == 'ebit':
        e(f's.pc = {hx(blk.fallthrough)};', 1)
        e('return A::kEnded;', 1)
    else:
        e(f's.pc = {hx(blk.fallthrough)};', 1)
        e('return A::kContinue;', 1)
    e('}', 0)
    e('', 0)


def write_if_changed(path, text):
    """Unchanged files keep their dates, so the build does not compile them again."""
    try:
        with open(path) as f:
            if f.read() == text:
                return False
    except OSError:
        pass
    with open(path, 'w') as f:
        f.write(text)
    return True


def main():
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    parts = 16
    if '--parts' in sys.argv:
        parts = int(sys.argv[sys.argv.index('--parts') + 1])
        args = [a for a in args if a != str(parts)]
    if '--recipe' in sys.argv and len(args) == 1:
        import vu1_recipe
        images, recipe_entries = vu1_recipe.capture_from_recipe()
        entries = {h: {pc for pc, _ in e} for h, e in recipe_entries.items()}
        out_dir = args[0]
    elif '--recipe' not in sys.argv and len(args) == 2:
        cap_dir, out_dir = args
        images = {}
        for path in glob.glob(os.path.join(cap_dir, 'img_*.bin')):
            h = os.path.basename(path)[4:-4]
            data = open(path, 'rb').read()
            if len(data) == CODE_SIZE:
                images[h] = data
        entries = {}
        for line in open(os.path.join(cap_dir, 'entries.txt')):
            f = line.split()
            if len(f) >= 2 and f[0] in images:
                entries.setdefault(f[0], set()).add(int(f[1], 16))
    else:
        raise SystemExit(__doc__)

    blocks = {}   # (pc, n, hash) -> Block
    refused = {}
    for h, code in images.items():
        seen = set()
        work = sorted(entries.get(h, ()))
        while work:
            pc = work.pop()
            if pc in seen or pc % 8 or pc >= CODE_SIZE:
                continue
            seen.add(pc)
            n = scan_block(code, pc)
            if n == 0:
                continue
            blk = Block(code, pc, n)
            key = (pc, n, blk.hash)
            if blk.refuse:
                refused[key] = blk.refuse
                continue
            blocks.setdefault(key, blk)
            work.extend(blk.successors())

    ordered = sorted(blocks.values(), key=lambda b: (b.pc, b.hash))
    os.makedirs(out_dir, exist_ok=True)
    written = set()
    per_part = [[] for _ in range(parts)]
    for i, blk in enumerate(ordered):
        per_part[i % parts].append(blk)
    used_parts = []
    for part, blks in enumerate(per_part):
        if not blks:
            continue
        used_parts.append(part)
        e = Emitter()
        e('// Generated by tools/vu1_aot.py from captured VU1 microcode. Do not edit.', 0)
        e('#include "runtime/ps2_vu1_aot.h"', 0)
        e('', 0)
        e(f'#define PART {part}', 0)
        e('template <>', 0)
        e(f'struct Vu1AotPart<{part}>', 0)
        e('{', 0)
        names = []
        for blk in blks:
            name = f'b{blk.pc:04x}_{blk.n}_{blk.hash:016x}'
            names.append(name)
            e(f'static uint32_t {name}(VU1Interpreter &vu);', 1)
            if not reads_status(blk):
                e(f'static uint32_t {name}_ln(VU1Interpreter &vu);', 1)
        e('};', 0)
        e('', 0)
        global LEAN
        for blk, name in zip(blks, names):
            LEAN = False
            emit_block(e, blk, name)
            if not reads_status(blk):
                LEAN = True
                emit_block(e, blk, name + '_ln')
                LEAN = False
        e(f'extern const Vu1AotBlockInfo kVu1AotPart{part}[] = {{', 0)
        for blk, name in zip(blks, names):
            ln = f'&Vu1AotPart<{part}>::{name}_ln' if not reads_status(blk) else 'nullptr'
            e(f'{{{hx(blk.pc)}, {blk.n}u, 0x{blk.hash:016X}ull, &Vu1AotPart<{part}>::{name}, {ln}}},', 1)
        e('};', 0)
        e(f'extern const size_t kVu1AotPart{part}Count = {len(blks)};', 0)
        written.add(write_if_changed(os.path.join(out_dir, f'vu1aot_part{part:02d}.cpp'), '\n'.join(e.lines) + '\n'))
    e = Emitter()
    e('// Generated by tools/vu1_aot.py. Do not edit.', 0)
    e('#include "runtime/ps2_vu1_aot.h"', 0)
    e('', 0)
    e('#include <vector>', 0)
    e('', 0)
    for part in used_parts:
        e(f'extern const Vu1AotBlockInfo kVu1AotPart{part}[];', 0)
        e(f'extern const size_t kVu1AotPart{part}Count;', 0)
    e('', 0)
    e('const Vu1AotBlockInfo *vu1AotBlocks(size_t &count)', 0)
    e('{', 0)
    e('static const std::vector<Vu1AotBlockInfo> all = []()', 1)
    e('{', 1)
    e('std::vector<Vu1AotBlockInfo> blocks;', 2)
    for part in used_parts:
        e(f'blocks.insert(blocks.end(), kVu1AotPart{part}, kVu1AotPart{part} + kVu1AotPart{part}Count);', 2)
    e('return blocks;', 2)
    e('}();', 1)
    e('count = all.size();', 1)
    e('return all.data();', 1)
    e('}', 0)
    written.add(write_if_changed(os.path.join(out_dir, 'vu1aot_index.cpp'), '\n'.join(e.lines) + '\n'))
    names = {f'vu1aot_part{part:02d}.cpp' for part in used_parts} | {'vu1aot_index.cpp'}
    for old in glob.glob(os.path.join(out_dir, 'vu1aot_part*.cpp')):
        if os.path.basename(old) not in names:
            os.remove(old)
            written.add(True)
    pairs = sum(b.n for b in ordered)
    print(f'{len(images)} images, {sum(len(v) for v in entries.values())} entries -> '
          f'{len(ordered)} blocks ({pairs} pairs) in {len(used_parts)} files; {len(refused)} refused; '
          + ('files updated' if True in written else 'no file changed'))
    reasons = {}
    for r in refused.values():
        reasons[r] = reasons.get(r, 0) + 1
    for r, c in sorted(reasons.items()):
        print(f'  refused: {c} x {r}')


if __name__ == '__main__':
    main()
