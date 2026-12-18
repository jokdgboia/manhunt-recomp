#!/usr/bin/env python3
"""Boot the recompiled game for a fixed time and keep its full log.

The runner writes its log with C++ streams; into a pipe or file those are
block-buffered and lost when the process is stopped. Giving it a
pseudo-terminal makes them line-buffered, so every line reaches the log.

Usage: python3 tools/run_boot.py SECONDS [LOG] [--skip-movies]
Runs from recomp/game (the disc files), passes the ELF and Manhunt.iso, and
writes recomp/bootN.log (next free N) unless LOG is given. Caps the log at
200 MB. Prints how the run ended and the log path.
"""
import os
import shutil
import re
import select
import signal
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GAME = os.path.join(ROOT, 'recomp', 'game')
WINDOWS = sys.platform == 'win32'
RUNNER = os.environ.get('PS2X_RUNNER') or os.path.join(ROOT, 'PS2Recomp', 'out', 'build', 'ps2xRuntime',
                                                      'ps2EntryRunner' + ('.exe' if WINDOWS else ''))
ELF = os.path.join(GAME, 'SLUS_208.27')
ISO = os.path.join(ROOT, 'Manhunt.iso')
LOG_CAP = 200 * 1000 * 1000


def next_log():
    used = [int(m.group(1)) for f in os.listdir(os.path.join(ROOT, 'recomp'))
            if (m := re.fullmatch(r'boot(\d+)\.log', f))]
    return os.path.join(ROOT, 'recomp', f'boot{max(used, default=0) + 1}.log')


def run_windows(seconds, log_path, env):
    """Windows has no pseudo-terminal: the output goes straight into the log (the
    runner's own log lines go to stderr, which is not buffered)."""
    with open(log_path, 'wb') as log:
        child = subprocess.Popen([RUNNER, ELF, ISO], cwd=GAME, stdin=subprocess.DEVNULL, stdout=log,
                                 stderr=subprocess.STDOUT, env=env)
        try:
            code = child.wait(seconds)
            ended = f'game exited with code {code}'
        except subprocess.TimeoutExpired:
            child.terminate()
            try:
                child.wait(5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
            ended = f'stopped after {seconds:g} s'
    size = os.path.getsize(log_path)
    print(f'{ended}; log {os.path.relpath(log_path, ROOT)} ({size / 1e6:.1f} MB)')


def main():
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    skip_movies = '--skip-movies' in sys.argv[1:]
    if len(args) not in (1, 2):
        raise SystemExit(__doc__)
    seconds = float(args[0])
    log_path = os.path.abspath(args[1]) if len(args) == 2 else next_log()
    env = dict(os.environ)
    # Test runs are silent unless asked otherwise (PS2X_MUTE=0).
    env.setdefault('PS2X_MUTE', '1')
    if skip_movies:
        env['PS2X_SKIP_MOVIES'] = '1'
    # Test runs save to their own memory card (recomp/testcard), first made as a
    # copy of the player's, so they never overwrite the player's progress.
    if 'PS2X_MC_ROOT' not in env:
        card = os.path.join(ROOT, 'recomp', 'testcard')
        if not os.path.isdir(card):
            os.makedirs(card)
            for slot in ('mc0', 'mc1'):
                source = os.path.join(GAME, slot)
                if os.path.isdir(source):
                    shutil.copytree(source, os.path.join(card, slot))
                else:
                    os.makedirs(os.path.join(card, slot))
        env['PS2X_MC_ROOT'] = os.path.join(card, 'mc0')

    # Never wake the display: waking it makes the player's TV switch to the
    # Mac's input (or turn on). The runner opens its window without an awake
    # screen (PS2X_HEADLESS_OK, raylib patched); macOS's caffeinate only keeps
    # the system itself from sleeping while the game runs.

    if WINDOWS:
        run_windows(seconds, log_path, env)
        return
    master, slave = os.openpty()
    child = subprocess.Popen([RUNNER, ELF, ISO], cwd=GAME, stdin=subprocess.DEVNULL,
                             stdout=slave, stderr=slave, env=env)
    os.close(slave)
    awake = None
    if sys.platform == 'darwin':
        awake = subprocess.Popen(['/usr/bin/caffeinate', '-i', '-w', str(child.pid)])

    written = 0
    ended = None
    deadline = time.monotonic() + seconds
    with open(log_path, 'wb') as log:
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                ended = f'stopped after {seconds:g} s'
                break
            ready, _, _ = select.select([master], [], [], min(left, 0.5))
            if ready:
                try:
                    data = os.read(master, 1 << 16)
                except OSError:          # child closed the terminal
                    data = b''
                if data:
                    data = data.replace(b'\r\n', b'\n')
                    log.write(data[:max(0, LOG_CAP - written)])
                    written += len(data)
                    if written >= LOG_CAP:
                        ended = 'stopped: log reached 200 MB'
                        break
                    continue
            if child.poll() is not None:
                break
        if child.poll() is None:
            child.send_signal(signal.SIGTERM)
            try:
                child.wait(5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
    os.close(master)
    if awake:
        awake.wait()

    code = child.returncode
    if ended is None:
        ended = (f'game exited with code {code}' if code >= 0
                 else f'game killed by signal {signal.Signals(-code).name}')
    print(f'{ended}; log {os.path.relpath(log_path, ROOT)} ({written / 1e6:.1f} MB)')


if __name__ == '__main__':
    main()
