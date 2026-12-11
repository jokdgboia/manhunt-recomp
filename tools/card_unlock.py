#!/usr/bin/env python3
"""Make a test memory card on which every story scene is unlocked in Select Scene.

    python3 tools/card_unlock.py SOURCE_CARD NEW_CARD

SOURCE_CARD and NEW_CARD are snapshot names in recomp/cards/ (tools/card.sh). The
new card is a copy of the source in which every save marks all 20 story scenes as
completed, so the main menu's Select Scene offers all of them: test runs can start
any scene, including ones the player has not reached. The player's own card
(recomp/game/mc0) and the source snapshot are never changed.

Manhunt's saves (MANHUNTn.SAV, 69,292 bytes, no checksum) keep one 176-byte
record per scene from byte 228: a 32-bit "completed" flag, then the star rating
(one byte) and the scene's statistics. Select Scene shows a scene when its flag
is set; scenes without stars get one.
"""
import glob
import os
import shutil
import struct
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CARDS = os.path.join(ROOT, 'recomp', 'cards')
SAVE_SIZE = 69292
TABLE, RECORD, SCENES = 228, 176, 20


def unlock(data):
    b = bytearray(data)
    for j in range(SCENES):
        struct.pack_into('<I', b, TABLE + RECORD * j, 1)
        if b[TABLE + RECORD * j + 4] == 0:
            b[TABLE + RECORD * j + 4] = 1
    return bytes(b)


def main():
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    src, dst = (os.path.join(CARDS, name) for name in sys.argv[1:3])
    if not os.path.isdir(src):
        raise SystemExit(f'no snapshot {src} (tools/card.sh list)')
    player = os.path.realpath(os.path.join(ROOT, 'recomp', 'game'))
    if os.path.realpath(dst).startswith(player) or os.path.realpath(dst) == os.path.realpath(src):
        raise SystemExit('refusing: the new card must be a new snapshot, not the player\'s card or the source')
    if os.path.exists(dst):
        shutil.rmtree(dst)
    shutil.copytree(src, dst)
    changed = 0
    for path in sorted(glob.glob(os.path.join(dst, 'mc*', '*', 'MANHUNT*.SAV'))):
        with open(path, 'rb') as f:
            data = f.read()
        if len(data) != SAVE_SIZE:
            print(f'  {os.path.relpath(path, CARDS)}: unexpected size {len(data)}, left as it is')
            continue
        with open(path, 'wb') as f:
            f.write(unlock(data))
        changed += 1
    print(f'{os.path.relpath(dst, ROOT)}: {changed} saves with all {SCENES} scenes unlocked')


if __name__ == '__main__':
    main()
