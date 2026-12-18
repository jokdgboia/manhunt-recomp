#!/usr/bin/env python3
"""Starts the recompiled Manhunt on macOS, Windows or Linux: backs up the memory
card, sets up the controls file, records the session log, then runs the play copy
(recomp/play, made by tools/build.py), or the build if there is none.

    python tools/launch.py              log to recomp/sessions/ only
    python tools/launch.py --terminal   also show the game's output here
    python tools/launch.py --dry-run    only say what would happen

Windows: Manhunt.bat (made by tools/build.py) starts this without a console.
MANHUNT_ROOT may name the project folder; otherwise it is the folder above this
script. (tools/launch.sh does the same on macOS for Manhunt.app.)
"""
import datetime
import os
import re
import shutil
import subprocess
import sys

ROOT = os.environ.get('MANHUNT_ROOT') or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WINDOWS = sys.platform == 'win32'
EXE = '.exe' if WINDOWS else ''
GAME = os.path.join(ROOT, 'recomp', 'game')
ELF = os.path.join(GAME, 'SLUS_208.27')
ISO = os.path.join(ROOT, 'Manhunt.iso')
CARDS = os.path.join(ROOT, 'recomp', 'cards')
LOGS = os.path.join(ROOT, 'recomp', 'sessions')
CONTROLS = os.path.join(ROOT, 'controls.txt')
DEFAULTS = os.path.join(ROOT, 'tools', 'controls_default.txt')
DRY = '--dry-run' in sys.argv


def say(text):
    print(text, flush=True)


def alert(text):
    """Where no console shows it (Windows, started from Manhunt.bat): a message box."""
    say(text)
    if WINDOWS and (sys.stdout is None or not sys.stdout.isatty()):
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, text, 'Manhunt could not start', 0x10)
        except Exception:
            pass


def runner():
    for path in (os.path.join(ROOT, 'recomp', 'play', 'ps2EntryRunner' + EXE),
                 os.path.join(ROOT, 'PS2Recomp', 'out', 'build', 'ps2xRuntime', 'ps2EntryRunner' + EXE)):
        if os.path.exists(path):
            return path
    return None


def controls():
    """controls.txt in the project folder, made from the defaults once; settings and
    keys added by later updates go to its end (lines already there stay as they are)."""
    if not os.path.exists(DEFAULTS):
        return
    if not os.path.exists(CONTROLS):
        if DRY:
            say('would create controls.txt from tools/controls_default.txt')
        else:
            shutil.copyfile(DEFAULTS, CONTROLS)
        return
    have = set()
    with open(CONTROLS, encoding='utf-8', errors='replace') as f:
        for line in f:
            m = re.match(r'\s*([a-z_0-9]+)\s*=', line)
            if m:
                have.add(m.group(1))
    added = []
    with open(DEFAULTS, encoding='utf-8', errors='replace') as f:
        for line in f:
            m = re.match(r'([a-z_0-9]+)\s*=', line)
            if m and m.group(1) not in have:
                added.append(line.rstrip('\n'))
    if added:
        if DRY:
            say(f'would add {len(added)} new settings to controls.txt')
        else:
            with open(CONTROLS, 'a', encoding='utf-8') as f:
                f.write(f'\n# Added by an update ({datetime.date.today():%Y-%m-%d}):\n' + '\n'.join(added) + '\n')


def back_up_card():
    """recomp/cards/auto-<date> before every session; the ten newest are kept
    (python tools/card.py list / load NAME brings one back)."""
    if not os.path.isdir(os.path.join(GAME, 'mc0')):
        return
    name = f'auto-{datetime.datetime.now():%Y%m%d_%H%M%S}'
    if DRY:
        say(f'would back up the memory card as recomp/cards/{name}')
        return
    temp = os.path.join(CARDS, name + '.tmp')
    shutil.rmtree(temp, ignore_errors=True)
    for slot in ('mc0', 'mc1'):
        source = os.path.join(GAME, slot)
        if os.path.isdir(source):
            shutil.copytree(source, os.path.join(temp, slot))
        else:
            os.makedirs(os.path.join(temp, slot))
    os.replace(temp, os.path.join(CARDS, name))
    say('Memory card backed up (recomp/cards)')
    autos = sorted(d for d in os.listdir(CARDS) if re.fullmatch(r'auto-2\d{7}_\d{6}', d))
    for old in autos[:-10]:
        shutil.rmtree(os.path.join(CARDS, old), ignore_errors=True)


def session_log():
    """recomp/sessions/play_<date>.log; the five newest are kept (with this one)."""
    os.makedirs(LOGS, exist_ok=True)
    old = sorted(f for f in os.listdir(LOGS) if re.fullmatch(r'play_\d{8}_\d{6}\.log', f))
    if not DRY:
        for f in old[:-4]:
            os.remove(os.path.join(LOGS, f))
    return os.path.join(LOGS, f'play_{datetime.datetime.now():%Y%m%d_%H%M%S}.log')


def main():
    exe = runner()
    if not exe or not os.path.exists(ISO) or not os.path.exists(ELF):
        alert(f'The game files were not found in {ROOT}.\nBuild the game first: python tools/build.py')
        return 1
    controls()
    back_up_card()
    log_path = session_log()
    try:
        with open(os.path.join(ROOT, 'recomp', 'play', 'BUILD.txt')) as f:
            build = 'Build: ' + f.read().strip()
    except OSError:
        build = 'Build: unknown'
    env = dict(os.environ, PS2X_KEYMAP=CONTROLS)
    command = [exe, ELF, ISO]
    if DRY:
        say(f'would run {" ".join(command)} in {GAME}, logging to {os.path.relpath(log_path, ROOT)}')
        return 0
    terminal = '--terminal' in sys.argv
    if terminal:
        say(build)
        say(f'Recording this session to {log_path}')
    with open(log_path, 'w', encoding='utf-8', errors='replace') as log:
        log.write(build + '\n')
        log.flush()
        if not terminal:
            return subprocess.call(command, cwd=GAME, env=env, stdin=subprocess.DEVNULL, stdout=log,
                                   stderr=subprocess.STDOUT)
        proc = subprocess.Popen(command, cwd=GAME, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace')
        for line in proc.stdout:
            sys.stdout.write(line)
            log.write(line)
        return proc.wait()


if __name__ == '__main__':
    sys.exit(main())
