#!/usr/bin/env python3
"""Read the Xbox game filesystem (XDVDFS) from a Redump or XISO disc image.

Usage:
  xdvdfs.py IMAGE list                 list every file with size
  xdvdfs.py IMAGE extract NAME OUTDIR  extract one file (path as listed, e.g. /default.xbe)
"""
import os
import struct
import sys

SECTOR = 2048
MAGIC = b'MICROSOFT*XBOX*MEDIA'
# Redump images hold a video partition first; XGD1 puts the game partition here.
CANDIDATE_BASES = (0, 0x18300000, 0x0FD90000, 0x02080000)


class XDVDFS:
    def __init__(self, path):
        self.f = open(path, 'rb')
        for base in CANDIDATE_BASES:
            self.f.seek(base + 32 * SECTOR)
            if self.f.read(len(MAGIC)) == MAGIC:
                self.base = base
                break
        else:
            raise SystemExit(f'{path}: no Xbox filesystem found')
        hdr = self.read(32 * SECTOR, SECTOR)
        self.root_sector, self.root_size = struct.unpack_from('<II', hdr, 20)

    def read(self, offset, size):
        self.f.seek(self.base + offset)
        return self.f.read(size)

    def files(self):
        """Return [(path, size, start_sector, is_dir)] sorted by path."""
        out = []
        self._walk(self.root_sector, self.root_size, '', out)
        return sorted(out)

    def _walk(self, sector, size, prefix, out):
        data = self.read(sector * SECTOR, size)
        stack, seen = [0], set()
        while stack:
            off = stack.pop() * 4
            if off in seen or off + 14 > len(data):
                continue
            seen.add(off)
            left, right, start, length, attr, nlen = struct.unpack_from('<HHIIBB', data, off)
            if left == 0xFFFF:  # padding
                continue
            name = data[off + 14:off + 14 + nlen].decode('latin1')
            stack += [x for x in (left, right) if x]
            path = f'{prefix}/{name}'
            if attr & 0x10:
                out.append((path + '/', 0, start, True))
                if length:
                    self._walk(start, length, path, out)
            else:
                out.append((path, length, start, False))


def main():
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    fs = XDVDFS(sys.argv[1])
    cmd = sys.argv[2]
    if cmd == 'list':
        for path, size, _, is_dir in fs.files():
            if not is_dir:
                print(f'{size:12d}  {path}')
    elif cmd == 'extract' and len(sys.argv) == 5:
        want = sys.argv[3].lower()
        match = [e for e in fs.files() if e[0].lower() == want and not e[3]]
        if not match:
            raise SystemExit(f'{sys.argv[3]} not found')
        path, size, start, _ = match[0]
        os.makedirs(sys.argv[4], exist_ok=True)
        dest = os.path.join(sys.argv[4], os.path.basename(path).lower())
        with open(dest, 'wb') as out:
            out.write(fs.read(start * SECTOR, size))
        print(f'wrote {dest} ({size} bytes)')
    else:
        raise SystemExit(__doc__)


if __name__ == '__main__':
    main()
