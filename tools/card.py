#!/usr/bin/env python3
"""Memory card snapshots, on any system (tools/card.sh does the same on macOS):

    python tools/card.py list          the snapshots in recomp/cards, newest first
    python tools/card.py save NAME     the player's card (recomp/game/mc0, mc1) as NAME
    python tools/card.py load NAME     NAME becomes the player's card (the current one is
                                       kept as before-load-<date>); close the game first
    python tools/card.py test NAME     test runs (tools/run_boot.py) use NAME

The launcher (tools/launch.py) saves auto-<date> before every session.
"""
import datetime
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CARDS = os.path.join(ROOT, 'recomp', 'cards')
GAME = os.path.join(ROOT, 'recomp', 'game')


def copy_card(source, dest):
    temp = dest + '.tmp'
    shutil.rmtree(temp, ignore_errors=True)
    for slot in ('mc0', 'mc1'):
        if os.path.isdir(os.path.join(source, slot)):
            shutil.copytree(os.path.join(source, slot), os.path.join(temp, slot))
        else:
            os.makedirs(os.path.join(temp, slot))
    shutil.rmtree(dest, ignore_errors=True)
    os.replace(temp, dest)


def game_running():
    if sys.platform == 'win32':
        out = subprocess.run(['tasklist', '/FI', 'IMAGENAME eq ps2EntryRunner.exe', '/FO', 'CSV', '/NH'],
                             capture_output=True, text=True).stdout
        return 'ps2EntryRunner.exe' in out
    out = subprocess.run(['ps', '-axo', 'command'], capture_output=True, text=True).stdout
    return 'recomp/play/ps2EntryRunner' in out


def main():
    args = sys.argv[1:]
    if not args or args[0] not in ('list', 'save', 'load', 'test') or (args[0] != 'list' and len(args) != 2):
        raise SystemExit(__doc__)
    if args[0] == 'list':
        names = sorted(os.listdir(CARDS), key=lambda n: os.path.getmtime(os.path.join(CARDS, n)),
                       reverse=True) if os.path.isdir(CARDS) else []
        print('\n'.join(names) if names else '(no snapshots yet)')
        return
    name = args[1]
    snapshot = os.path.join(CARDS, name)
    if args[0] == 'save':
        os.makedirs(CARDS, exist_ok=True)
        copy_card(GAME, snapshot)
        print(f"saved the player's card as recomp/cards/{name}")
        return
    if not os.path.isdir(snapshot):
        raise SystemExit(f"no snapshot named '{name}' (see: python tools/card.py list)")
    if args[0] == 'test':
        copy_card(snapshot, os.path.join(ROOT, 'recomp', 'testcard'))
        print(f"test runs now use snapshot '{name}'")
        return
    if game_running():
        raise SystemExit('close the game first')
    copy_card(GAME, os.path.join(CARDS, f'before-load-{datetime.datetime.now():%Y%m%d_%H%M%S}'))
    for slot in ('mc0', 'mc1'):
        shutil.rmtree(os.path.join(GAME, slot), ignore_errors=True)
        shutil.copytree(os.path.join(snapshot, slot), os.path.join(GAME, slot))
    print(f"the player's card is now snapshot '{name}'")


if __name__ == '__main__':
    main()
