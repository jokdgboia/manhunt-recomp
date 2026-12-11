#!/usr/bin/env python3
"""Performance test set: play fixed stretches of the game and measure them the same
way every time, to compare builds.

  python3 tools/perf.py run [ROUTE ...] [--label NAME] [--runner PATH] [--repeat N]
  python3 tools/perf.py show LABEL [LABEL ...]    saved results side by side

Routes (muted, each from its own memory card copy, the player's controls.txt settings:
GPU picture, widescreen, texture pack):
  cutscene  new game, early movie skip, scene 1's camcorder intro: the opening's
            heaviest 3D (one 3.9 MB transfer of 3D work per frame)
  scene2    the end-of-scene-1 save: scene 2's title, camcorder intro and a walk
  mall      the player's save state in the Mall (scene 12, a copy kept in
            recomp/perf/states/mall), standing still

Measured in each route's window (host seconds after start):
  fps    game frames per 2 s / 2: share of 2-s windows at 30, 25-29, 20-24, < 20
  speed  lowest % of real PS2 speed, sound gaps
  vu1    the 3D vector unit's time per game frame on the Mac and on a PS2 (frame log,
         PS2X_FRAMELOG): p50 / p90 / max, the Mac/PS2 ratio, the 3D worker's busy share
  cpu    the whole process's CPU use in cores, resident memory in MB
Results: recomp/perf/LABEL/ROUTE.json (game-derived logs: recomp/perf/ stays out of git).
Measure with nothing else busy: the movie upscaler and Upscayl take the same GPU and
cores (the tool says so). Never while the player's game runs.
"""
import argparse
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GAME = os.path.join(ROOT, 'recomp', 'game')
BASE = os.path.join(ROOT, 'recomp', 'perf')
BUILD_RUNNER = os.path.join(ROOT, 'PS2Recomp', 'out', 'build', 'ps2xRuntime', 'ps2EntryRunner')
PLAYER = os.path.join(ROOT, 'recomp', 'play', 'ps2EntryRunner')
VU1_MHZ = 294.912

ROUTES = {
    'cutscene': dict(seconds=75, card='scene2', presses='v880:X,v1200:X,v1450:X', window=(35, 65)),
    'scene2': dict(seconds=85, card='player-scene2',
                   presses='v880:X,v1150:D,v1180:D,v1220:X,v1350:X,v1450:D,v1480:D,v1540:X'
                           ',v2400:LU:400,v2850:RR:40,v2900:LU:400,v3350:RL:40,v3400:LU:500',
                   window=(30, 80)),
    'mall': dict(seconds=70, card='scene2', presses='', window=(28, 64), skip_movies=True,
                 state='mall', state_at=16),
    # The Mall's start from the player's mid-scene save (regress.py level-mall): the
    # game made ~45 frames per 2 s there (2026-12-11).
    'mallstart': dict(seconds=100, card='tests-20261208_145635',
                      presses='v880:X,v1150:D,v1180:D,v1220:X,v1350:X,v1600:D,v1660:D,v1720:D,v1870:X',
                      window=(45, 95)),
}


def busy_elsewhere():
    """Other work that would skew the numbers, and whether the player's game runs."""
    out = subprocess.run(['ps', '-axo', 'command'], capture_output=True, text=True).stdout.splitlines()
    playing = any(line == PLAYER or line.startswith(PLAYER + ' ') for line in out)
    others = [name for name in ('movie_upscale.py', 'upscayl-bin', 'regress.py')
              if any(name in line for line in out)]
    return playing, others


def cpu_seconds(pid):
    text = subprocess.run(['ps', '-o', 'time=', '-p', str(pid)], capture_output=True, text=True).stdout.strip()
    if not text:
        return None
    total = 0.0
    for part in text.split(':'):
        total = total * 60 + float(part)
    return total


def rss_mb(pid):
    text = subprocess.run(['ps', '-o', 'rss=', '-p', str(pid)], capture_output=True, text=True).stdout.strip()
    return int(text) / 1024 if text else None


def quantile(values, q):
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(q * (len(ordered) - 1))))]


def perf_windows(log, window):
    rows = []
    for line in open(log, errors='replace'):
        if not line.startswith('[perf] t='):
            continue
        row = {}
        for key, value in re.findall(r'(\w+)=([-\d.]+)', line):
            try:
                row.setdefault(key, float(value))
            except ValueError:
                pass
        if window[0] <= row.get('t', -1) <= window[1]:
            rows.append(row)
    return rows


def frame_log(path, seconds):
    """Per game frame: the 3D unit's Mac time and PS2 time (VIF1 jobs between flips)."""
    events = []
    for line in open(path):
        p = line.split()
        if len(p) >= 5:
            events.append((int(p[0]), p[1], int(p[2]), int(p[3]), int(p[4])))
    frames, current, kind, worker_us = [], None, None, 0
    for us, k, a, b, c in events:
        if k == 'S':
            kind = b
        elif k == 'E':
            worker_us += a
            if current is not None and kind == 1:
                current['mac'] += a / 1000
                current['ps2'] += c / VU1_MHZ / 1000
        elif k == 'V' and b == 1:
            if current is not None and current['ps2'] > 0:
                frames.append(current)
            current = {'mac': 0.0, 'ps2': 0.0}
    mac = [f['mac'] for f in frames]
    ps2 = [f['ps2'] for f in frames]
    return {
        'frames': len(frames),
        'mac_ms': [round(quantile(mac, q), 1) for q in (0.5, 0.9)] + [round(max(mac), 1)] if mac else None,
        'ps2_ms': [round(quantile(ps2, q), 1) for q in (0.5, 0.9)] + [round(max(ps2), 1)] if ps2 else None,
        'ratio': round(sum(mac) / sum(ps2), 2) if ps2 and sum(ps2) else None,
        'worker_busy': round(worker_us / 1e6 / seconds, 2),
    }


def run_route(name, route, runner, label, attempt_note=''):
    out_dir = os.path.join(BASE, label)
    tmp = os.path.join(BASE, 'tmp', name)
    os.makedirs(out_dir, exist_ok=True)
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    card = os.path.join(tmp, 'card')
    shutil.copytree(os.path.join(ROOT, 'recomp', 'cards', route['card']), card)
    env = dict(os.environ)
    start, end = route['window']
    env.update({'PS2X_RUNNER': runner, 'PS2X_MC_ROOT': os.path.join(card, 'mc0'),
                'PS2X_FRAMELOG': f'{start}:{end - start}'})
    if route['presses']:
        env['PS2X_AUTOPRESS'] = route['presses']
    if route.get('state'):
        state_dir = os.path.join(BASE, 'states', route['state'])
        if not os.path.exists(os.path.join(state_dir, 'quick.ps2state')):
            print(f'  {name}: no state in {state_dir} (copy one there as quick.ps2state); skipped')
            return None
        # Its own copy: F5 in a test would otherwise overwrite the player's.
        run_states = os.path.join(tmp, 'states')
        shutil.copytree(state_dir, run_states)
        env['PS2X_SAVESTATE_DIR'] = run_states
        env['PS2X_SAVESTATE_AT'] = f'load:{route["state_at"]}'
    framelog = os.path.join(GAME, 'framelog.txt')
    if os.path.exists(framelog):
        os.remove(framelog)
    log = os.path.join(tmp, 'run.log')
    args = [sys.executable, os.path.join(ROOT, 'tools', 'run_boot.py'), str(route['seconds']), log]
    if route.get('skip_movies'):
        args.append('--skip-movies')
    launched = time.time()
    proc = subprocess.Popen(args, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    pid, cpu0, cpu1, rss = None, None, None, None
    while proc.poll() is None:
        elapsed = time.time() - launched
        if pid is None:
            found = subprocess.run(['pgrep', '-n', '-f', '^' + re.escape(runner)], capture_output=True, text=True).stdout.strip()
            pid = int(found) if found else None
        if pid and cpu0 is None and elapsed >= start:
            cpu0 = (time.time(), cpu_seconds(pid))
        if pid and cpu0 and cpu1 is None and elapsed >= end:
            cpu1 = (time.time(), cpu_seconds(pid))
            rss = rss_mb(pid)
        time.sleep(0.25)
    result = {'route': name, 'label': label, 'runner': runner, 'window': [start, end]}
    if not os.path.exists(log):
        print(f'  {name}: the game did not start (no log)')
        return None
    rows = perf_windows(log, route['window'])
    if len(rows) < 3:
        print(f'  {name}: too few [perf] lines ({len(rows)}): see {log}')
        return None
    fps = [r['gameframes'] / 2 for r in rows]
    result['fps'] = {'windows': len(fps), 'at30': round(sum(f >= 29 for f in fps) / len(fps), 3),
                     '25-29': sum(25 <= f < 29 for f in fps), '20-24': sum(20 <= f < 25 for f in fps),
                     'below20': sum(f < 20 for f in fps), 'mean': round(statistics.mean(fps), 2)}
    result['speed_min'] = min(r['speed'] for r in rows)
    result['sound_gaps'] = int(sum(r.get('gaps', 0) for r in rows))
    result['vif1_pct'] = round(statistics.mean(r.get('vif1', 0) for r in rows), 1)
    result['paced_pct'] = round(statistics.mean(r.get('paced', 0) for r in rows), 1)
    if cpu0 and cpu1 and cpu0[1] is not None and cpu1[1] is not None:
        result['cores'] = round((cpu1[1] - cpu0[1]) / (cpu1[0] - cpu0[0]), 2)
    result['rss_mb'] = round(rss) if rss else None
    if os.path.exists(framelog):
        shutil.move(framelog, os.path.join(tmp, 'framelog.txt'))
        result['vu1'] = frame_log(os.path.join(tmp, 'framelog.txt'), end - start)
    if route.get('state'):
        text = open(log, errors='replace').read()
        result['state_loaded'] = '[savestate] State loaded' in text
    with open(os.path.join(out_dir, f'{name}.json'), 'w') as f:
        json.dump(result, f, indent=1)
    return result


def describe(r):
    if not r:
        return 'n/a'
    v = r.get('vu1') or {}
    mac, ps2 = v.get('mac_ms'), v.get('ps2_ms')
    vu = (f"3D {mac[0]}/{mac[1]}/{mac[2]} ms vs PS2 {ps2[0]}/{ps2[1]}/{ps2[2]} (x{v.get('ratio')}), "
          f"3D worker {round(100 * v.get('worker_busy', 0))}%") if mac and ps2 else '3D n/a'
    return (f"30 fps {round(100 * r['fps']['at30'])}% (mean {r['fps']['mean']}), speed>={r['speed_min']}%, "
            f"gaps {r['sound_gaps']}; {vu}; {r.get('cores')} cores, {r.get('rss_mb')} MB")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    sub = ap.add_subparsers(dest='cmd', required=True)
    run = sub.add_parser('run')
    run.add_argument('routes', nargs='*')
    run.add_argument('--label', default=None)
    run.add_argument('--runner', default=BUILD_RUNNER)
    run.add_argument('--repeat', type=int, default=1)
    show = sub.add_parser('show')
    show.add_argument('labels', nargs='+')
    args = ap.parse_args()

    if args.cmd == 'show':
        for name in ROUTES:
            print(name)
            for label in args.labels:
                path = os.path.join(BASE, label, f'{name}.json')
                r = json.load(open(path)) if os.path.exists(path) else None
                print(f'  {label:>18}: {describe(r)}')
        return

    playing, others = busy_elsewhere()
    if playing:
        raise SystemExit('The player\'s game is running: not measuring now.')
    if others:
        print(f'Warning: {", ".join(others)} running: GPU and cores are shared, numbers will be noisy.')
    args.runner = os.path.abspath(args.runner)  # the game starts in recomp/game
    if not os.path.isfile(args.runner):
        raise SystemExit(f'no runner at {args.runner}')
    label = args.label or subprocess.run(['git', '-C', os.path.join(ROOT, 'PS2Recomp'), 'describe', '--always', '--dirty'],
                                         capture_output=True, text=True).stdout.strip()
    for name in args.routes or list(ROUTES):
        if name not in ROUTES:
            raise SystemExit(f'unknown route {name}; routes: {", ".join(ROUTES)}')
        for k in range(args.repeat):
            tag = label if args.repeat == 1 else f'{label}-{k + 1}'
            print(f'{name} ({tag}): playing {ROUTES[name]["seconds"]} s ...', flush=True)
            r = run_route(name, ROUTES[name], args.runner, tag)
            print(f'  {describe(r)}', flush=True)


if __name__ == '__main__':
    main()
