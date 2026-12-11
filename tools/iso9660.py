#!/usr/bin/env python3
"""Read files from an ISO9660 disc image (PS2 DVD/CD images).

Usage:
  iso9660.py IMAGE list                 list every file with size
  iso9660.py IMAGE cat NAME             print a small file (e.g. /SYSTEM.CNF)
  iso9660.py IMAGE extract NAME OUTDIR  extract one file
  iso9660.py IMAGE extract-all OUTDIR   extract every file (the game's folder tree)
"""
import os
import struct
import sys

SECTOR = 2048


class ISO:
    def __init__(self, path):
        self.f = open(path, 'rb')
        pvd = self.read(16 * SECTOR, SECTOR)
        if pvd[1:6] != b'CD001' or pvd[0] != 1:
            raise SystemExit(f'{path}: no ISO9660 primary volume descriptor')
        self.system_id = pvd[8:40].decode('ascii', 'replace').strip()
        self.volume_id = pvd[40:72].decode('ascii', 'replace').strip()
        root = pvd[156:156 + 34]
        self.root = struct.unpack_from('<I', root, 2)[0], struct.unpack_from('<I', root, 10)[0]

    def read(self, offset, size):
        self.f.seek(offset)
        return self.f.read(size)

    def files(self):
        out = []
        self._walk(*self.root, '', out, set())
        return sorted(out)

    def _walk(self, lba, size, prefix, out, seen):
        if lba in seen:
            return
        seen.add(lba)
        data = self.read(lba * SECTOR, size)
        pos = 0
        while pos < len(data):
            rec_len = data[pos]
            if rec_len == 0:  # records never span sectors; skip to next sector
                pos = (pos // SECTOR + 1) * SECTOR
                continue
            ext = struct.unpack_from('<I', data, pos + 2)[0]
            length = struct.unpack_from('<I', data, pos + 10)[0]
            flags = data[pos + 25]
            nlen = data[pos + 32]
            raw = data[pos + 33:pos + 33 + nlen]
            pos += rec_len
            if raw in (b'\x00', b'\x01'):
                continue
            name = raw.decode('ascii', 'replace')
            if flags & 2:
                out.append((f'{prefix}/{name}/', 0, ext, True))
                self._walk(ext, length, f'{prefix}/{name}', out, seen)
            else:
                out.append((f'{prefix}/{name.split(";")[0]}', length, ext, False))

    def find(self, name):
        want = name.lower().split(';')[0]
        for e in self.files():
            if e[0].lower() == want and not e[3]:
                return e
        raise SystemExit(f'{name} not found')


def main():
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    iso = ISO(sys.argv[1])
    cmd = sys.argv[2]
    if cmd == 'list':
        print(f'# system: {iso.system_id}  volume: {iso.volume_id}')
        for path, size, _, is_dir in iso.files():
            if not is_dir:
                print(f'{size:12d}  {path}')
    elif cmd == 'cat' and len(sys.argv) == 4:
        _, size, lba, _ = iso.find(sys.argv[3])
        sys.stdout.write(iso.read(lba * SECTOR, min(size, 65536)).decode('latin1'))
    elif cmd == 'extract-all' and len(sys.argv) == 4:
        root = os.path.abspath(sys.argv[3])
        count = total = 0
        for path, size, lba, is_dir in iso.files():
            dest = os.path.abspath(os.path.join(root, path.lstrip('/')))
            if not dest.startswith(root + os.sep):
                raise SystemExit(f'refusing path outside {root}: {path}')
            if is_dir:
                os.makedirs(dest, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, 'wb') as out:
                iso.f.seek(lba * SECTOR)
                left = size
                while left:
                    chunk = iso.f.read(min(left, 8 << 20))
                    if not chunk:
                        raise SystemExit(f'image ends early inside {path}')
                    out.write(chunk)
                    left -= len(chunk)
            count += 1
            total += size
        print(f'wrote {count} files ({total / 1e9:.2f} GB) to {root}')
    elif cmd == 'extract' and len(sys.argv) == 5:
        path, size, lba, _ = iso.find(sys.argv[3])
        os.makedirs(sys.argv[4], exist_ok=True)
        dest = os.path.join(sys.argv[4], os.path.basename(path))
        with open(dest, 'wb') as out:
            out.write(iso.read(lba * SECTOR, size))
        print(f'wrote {dest} ({size} bytes)')
    else:
        raise SystemExit(__doc__)


if __name__ == '__main__':
    main()
