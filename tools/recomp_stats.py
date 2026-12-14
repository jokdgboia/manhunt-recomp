#!/usr/bin/env python3
"""Collect Manhunt PS2 recomp progress into small JSON files for the dashboard.

Run from anywhere:  python3 tools/recomp_stats.py
Writes recomp/dashboard/{stages,metrics,maps,errors,current,changes,speed,timesplit,
milestones,spots,scenes,perf}.json,
each {rows, meta}.
Only counts and step names are written; no machine-specific paths.

Two function maps exist: the analyzer's quick scan (recomp/) and Ghidra's
(recomp/ghidra/). "Current" figures come from Ghidra's once it has run.
"""
import collections
import datetime
import glob
import json
import os
import re
import tomllib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, 'recomp', 'dashboard')
SELF = os.path.abspath(__file__)


def p(*parts):
    return os.path.join(ROOT, *parts)


def read(path):
    try:
        with open(path, errors='replace') as f:
            return f.read()
    except FileNotFoundError:
        return ''


def load_toml(path):
    try:
        with open(path, 'rb') as f:
            return tomllib.load(f)
    except FileNotFoundError:
        return {}


# Instruction encodings that do not exist on the PS2's R5900 CPU: when the
# recompiler meets one, it is decoding data (or vector-unit code) as if it were
# main-CPU code, usually because a guessed function boundary is wrong.
INVALID = {
    'Unhandled SPECIAL instruction': {0x01, 0x05, 0x0E, 0x15, 0x1C, 0x1D, 0x1E, 0x1F,
                                      0x35, 0x37, 0x39, 0x3D},
    'Unhandled opcode': {0x13, 0x1D, 0x1E},
    'Unhandled COP0 instruction format': {0x09, 0x0A, 0x12, 0x1A, 0x1B},
    'Unhandled COP2 format': {0x00, 0x0A},
    'Unhandled FPU instruction': {0x0A},  # format field
}


def classify(msg):
    for prefix, bad in INVALID.items():
        if msg.startswith(prefix):
            m = re.search(r'(?:format )?0x([0-9A-Fa-f]+)', msg)
            if m and int(m.group(1), 16) in bad:
                return 'Not a PS2 instruction'
    return 'Needs a look'


def recomp_run(log_path, out_dir):
    """Summarise one recompiler run: its log and its generated C++ folder."""
    log = read(log_path)
    errors = re.findall(r'\[error\] (\S+) function=(\S+) addr=\S+ - (.*?) raw=', log)
    files = [f for f in os.listdir(out_dir) if f.endswith('.cpp')] if os.path.isdir(out_dir) else []
    sizes = {f: os.path.getsize(os.path.join(out_dir, f)) for f in files}
    code_sizes = [s for f, s in sizes.items() if f != 'register_functions.cpp']
    return {
        'ran': bool(log),
        'errors': errors,
        'unhandled_instructions': len(errors),
        'functions_with_errors': len({fn for _, fn, _ in errors}),
        'warnings': len(re.findall(r'\[warning\]', log)),
        'cpp_files': len(files),
        'cpp_mb': round(sum(sizes.values()) / 1e6, 1),
        'largest_mb': round(max(code_sizes) / 1e6, 1) if code_sizes else None,
    }


def status(done, running=False, failed=False, waiting=False):
    if failed:
        return 'failed'
    if done:
        return 'done'
    if running:
        return 'running'
    return 'waiting' if waiting else 'to do'


# --- Quick scan (PS2Recomp analyzer) ---
analyzer_log = read(p('recomp', 'analyzer.log'))
quick_funcs = re.findall(r'^Function (\S+) signature analysis', analyzer_log, re.M)


def summary_num(pattern):
    m = re.search(pattern, analyzer_log)
    return int(m.group(1)) if m else None


library_stubs_analyzer = summary_num(r'- (\d+) library functions to stub')
library_unhandled = summary_num(r'- (\d+) detected library functions without runtime handlers')
quick = recomp_run(p('recomp', 'recomp.log'), p('recomp', 'output'))

# --- Ghidra map ---
ghidra_export = load_toml(p('recomp', 'ghidra', 'manhunt_ghidra.toml'))
ghidra_counts = ghidra_export.get('ghidra_export', {})
ghidra_stubs = len(ghidra_export.get('general', {}).get('stubs', []))
merged_stubs = len(load_toml(p('recomp', 'ghidra', 'manhunt_merged.toml')).get('general', {}).get('stubs', []))
ghidra = recomp_run(p('recomp', 'ghidra', 'recomp.log'), p('recomp', 'ghidra', 'output'))
current = ghidra if ghidra['ran'] else quick

# --- Build, disc, boot ---
build_log = read(p('recomp', 'build_runner.log'))
runner_bin = p('PS2Recomp', 'out', 'build', 'ps2xRuntime', 'ps2EntryRunner')
build_failed = bool(re.search(r'\berror:|\*\*\* \[', build_log))
building = bool(build_log) and not os.path.exists(runner_bin) and not build_failed
game_dir = p('recomp', 'game')
RUNTIME_FILES = {'ps2_log.txt', 'imgui.ini'}   # written there by the runner, not from the disc
disc_sizes = [os.path.getsize(os.path.join(d, f))
              for d, _, fs in os.walk(game_dir) for f in fs
              if not (d == game_dir and f in RUNTIME_FILES)
              and os.path.relpath(d, game_dir).split(os.sep)[0] not in ('mc0', 'mc1')
              ] if os.path.isdir(game_dir) else []
elf_path = p('extracted', 'ps2', 'SLUS_208.27')
ghidra_csv = os.path.exists(p('recomp', 'ghidra', 'manhunt_functions.csv'))


def csv_starts(path):
    rows = read(path).splitlines()[1:]
    return {r.split(',')[1] for r in rows if r.count(',') >= 3}


# Functions tools/merge_stubs.py added where Ghidra left code undecoded.
gap_functions = len(csv_starts(p('recomp', 'ghidra', 'manhunt_functions_fixed.csv'))
                    - csv_starts(p('recomp', 'ghidra', 'manhunt_functions.csv')))

def latest_boot_log():
    """Newest run log in recomp/ (bootN.log from tools/run_boot.py, or a named one)."""
    logs = [f for f in os.listdir(p('recomp')) if re.fullmatch(r'boot[_a-z]*\d+\.log|play\d+\.log', f)]
    if not logs:
        return None, 0
    logs.sort(key=lambda f: os.path.getmtime(p('recomp', f)))
    return logs[-1], len(logs)


def boot_status():
    """The newest run log decides the step."""
    name, count = latest_boot_log()
    if not name:
        return 'to do', 'Runner starts the game code'
    text = read(p('recomp', name))
    if 'Failed to determine Monitor' in text and len(text.splitlines()) < 40:
        return 'waiting', 'Needs a window on a screen that is awake'
    found = []
    modules = text.count('[SIF module] load-buffer-emulated')
    if modules:
        found.append(f'{modules} IOP modules loaded')
    if '[frame:upload]' in text:
        found.append('drawing frames')
    if text.count('[dma:start] ch=VIF1') > 50 and 'lgAud' in text:
        found.append('reaches the main menu (drawn by the game)')
    if 'SAMPMAN INITIALISED' in text:
        found.append('sound driver starts and loads its banks')
    movie_frames = text.count('[MPEG:GetPicture:FRAME]')
    on_screen = any(int(n) > 0 for n in re.findall(r'\[shot\] \S+ vram nonzero: fb0=(\d+)', text))
    if movie_frames:
        found.append('intro movie visible' if on_screen else 'intro movie decoding (picture not on screen yet)')
    elif on_screen:
        found.append('picture on screen')
    stop = re.search(r'missing-target\] kind=\S+ op=\S+ source=\S+ target=(0x[0-9a-f]+)', text)
    if stop:
        found.append(f'stops at untranslated code {stop.group(1)}')
    elif 'unresolved LBN' in text:
        found.append('stops: disc read failed')
    reached_menu = any(f.startswith('reaches the main menu') for f in found)
    return ('done' if reached_menu and not stop else 'running'), f'Run {count}: ' + (', '.join(found) or 'reading where it stops')


def spu2_status():
    """Sound processor emulation: voices keyed on in the newest run means it plays."""
    name, _ = latest_boot_log()
    text = read(p('recomp', name)) if name else ''
    if '[spu2:kon]' in text:
        return 'running', 'Plays the menu music and sound effects; reverb and streamed PCM input not emulated yet'
    return 'to do', 'Music, voices and effects'


def first_level_status():
    """The first level's files streamed in after a new game means it loads."""
    name, _ = latest_boot_log()
    text = read(p('recomp', name)) if name else ''
    if 'Untextured polys in this level' in text or 'JURY_T' in text:
        return 'done', ('The first level loads, the intro plays and the game hands over control: Cash in the alley with '
                        'textures, shadows, lamp glows and the HUD. Fixed on the way: 128-bit vector instructions that were '
                        'translated wrongly (garbage 3D), a video-memory shortage that left most textures and the ped shadow '
                        'out, texture uploads that reached the graphics chip ahead of the models using them (coloured noise), '
                        'and the square-root and float-to-integer instructions (black screen once you take control)')
    return 'to do', 'After "Game Saved Successfully" the game should load the first level'


def speed_status():
    """In-level speed from the newest run log: game frames (vsyncs) per host frame."""
    name, _ = latest_boot_log()
    text = read(p('recomp', name)) if name else ''
    ticks = re.findall(r'\[run:tick\] tick=(\d+) .*? vsync=(\d+)', text)
    detail = ('Drawing now runs on its own thread; the vector unit (VU1) emulation is the main cost '
              'and is being optimised (cycle-exact, so results stay identical)')
    if len(ticks) >= 5 and ('Untextured polys in this level' in text or 'JURY_T' in text):
        (t0, v0), (t1, v1) = ticks[-5], ticks[-1]
        if int(t1) > int(t0):
            percent = round(100 * (int(v1) - int(v0)) / (int(t1) - int(t0)))
            return 'running', f'In the level the game runs at about {percent}% of real PS2 speed. ' + detail
    return 'running', detail


def new_game_status():
    """Menus through the autosave: a save file written by one of the last 20 runs
    marks it done. (Once the card holds an in-progress save, a new game only asks
    to overwrite it and writes at the first save point, which short runs miss.)"""
    logs = [f for f in os.listdir(p('recomp')) if re.fullmatch(r'boot[_a-z]*\d+\.log|play\d+\.log', f)]
    logs.sort(key=lambda f: os.path.getmtime(p('recomp', f)))
    saved = False
    for name in logs[-20:]:
        text = read(p('recomp', name))
        # An Open (any descriptor: the game may have read its save first) and a Write.
        if re.search(r'Sync cmd=2 result=[1-9]', text) and 'Sync cmd=6 result=' in text:
            saved = True
            break
    return status(saved), 'Menus, brightness, difficulty and autosave work; the save is written to the virtual memory card'


stages = [
    ('Identify the disc', status(os.path.exists(p('Manhunt.iso'))), 'USA release SLUS-20827, v1.02'),
    ('Extract the game program', status(os.path.exists(elf_path)), 'SLUS_208.27, 4.5 MB'),
    ('Build PS2Recomp tools', status(os.path.exists(p('PS2Recomp', 'out', 'build', 'ps2xRecomp', 'ps2_recomp'))), 'Recompiler and analyzer'),
    ('Find functions (quick scan)', status(bool(quick_funcs)), 'Guessed boundaries; test-only path'),
    ('First translation to C++', status(quick['ran']), 'From the quick scan; superseded'),
    ('Install Ghidra', status(os.path.exists(p('third_party', 'ghidra_12.2_PUBLIC', 'support', 'analyzeHeadless'))), 'Ghidra 12.2, Java 25, PS2 extension, native decompiler'),
    ('Map functions with Ghidra', status(ghidra_csv, running=os.path.exists(p('recomp', 'ghidra', 'headless.out'))), 'Accurate boundaries, capped where Ghidra overran'),
    ('Translate again from Ghidra\'s map', status(ghidra['ran']),
     'Library stand-ins merged from both tools' +
     (f'; {gap_functions} functions Ghidra missed added' if gap_functions else '')),
    ('Extract the disc files', status(os.path.isdir(game_dir), waiting=True), 'About 2.6 GB'),
    ('Compile the Mac runner', status(os.path.exists(runner_bin), building, build_failed), 'Native Apple Silicon binary'),
    ('First boot', *boot_status()),
    ('Start a new game', *new_game_status()),
    ('Emulate the sound chip (SPU2)', *spu2_status()),
    ('Load the first level', *first_level_status()),
    ('Run at full speed', *speed_status()),
]
stage_rows = [{'step': i + 1, 'stage': s, 'status': st, 'detail': d} for i, (s, st, d) in enumerate(stages)]

metrics_rows = [{
    'map': 'Ghidra' if ghidra['ran'] else 'Quick scan',
    'program_mb': round(os.path.getsize(elf_path) / 1e6, 1) if os.path.exists(elf_path) else None,
    'disc_files': len(disc_sizes) or None,
    'disc_gb': round(sum(disc_sizes) / 1e9, 2) if disc_sizes else None,
    'quick_functions': len(quick_funcs),
    'ghidra_functions': ghidra_counts.get('function_count'),
    'ghidra_labels': ghidra_counts.get('code_label_count'),
    'library_total': (library_stubs_analyzer + library_unhandled
                      if library_stubs_analyzer is not None and library_unhandled is not None else None),
    'library_stubs': merged_stubs or library_stubs_analyzer,
    'stubs_from_analyzer': (merged_stubs - ghidra_stubs) if merged_stubs else library_stubs_analyzer,
    'stubs_from_ghidra': ghidra_stubs if merged_stubs else 0,
    'library_unhandled': library_unhandled,
    'cpp_files': current['cpp_files'],
    'cpp_mb': current['cpp_mb'],
    'largest_mb': current['largest_mb'],
    'unhandled_instructions': current['unhandled_instructions'],
    'functions_with_errors': current['functions_with_errors'],
}]

maps_rows = []
for name, run, functions in (('Quick scan', quick, len(quick_funcs)),
                             ('Ghidra', ghidra, ghidra_counts.get('function_count'))):
    if run['ran']:
        maps_rows.append({
            'map': name,
            'functions': functions,
            'unhandled_instructions': run['unhandled_instructions'],
            'functions_with_errors': run['functions_with_errors'],
            'largest_mb': run['largest_mb'],
            'cpp_files': run['cpp_files'],
            'cpp_mb': run['cpp_mb'],
        })

kinds = collections.Counter(msg for _, _, msg in current['errors'])
error_rows = [{'kind': k, 'count': n, 'verdict': classify(k)} for k, n in kinds.most_common()]


# --- Detail for following the work: current task, change log, speed per run, profile split ---

def load_notes():
    """recomp/dashboard/notes.json: the current task's sub-steps, the backlog and the change log, kept by hand."""
    try:
        with open(p('recomp', 'dashboard', 'notes.json')) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


notes = load_notes()
task = notes.get('current', {})
current_rows = [{'order': i + 1, 'step': s['step'], 'status': s['status'], 'detail': s.get('detail', ''),
                 'task': task.get('task', ''), 'why': task.get('why', ''), 'updated': task.get('updated', '')}
                for i, s in enumerate(task.get('steps', []))]
change_rows = sorted(notes.get('changes', []), key=lambda c: c['when'], reverse=True)
backlog_rows = [{'order': i + 1, 'item': b['item'], 'status': b.get('status', 'to do'),
                 'detail': b.get('detail', ''), 'added': b.get('added', '')}
                for i, b in enumerate(notes.get('backlog', []))]

def gxt_titles(path):
    """Scene titles by number (LVL_1.. in the game's GAME.GXT: a TKEY table of
    (offset, 8-byte key) and a TDAT block of UTF-16 strings). Used only to match
    save titles; no text is written out."""
    try:
        b = open(path, 'rb').read()
    except FileNotFoundError:
        return {}
    if b[:4] != b'TKEY':
        return {}
    size = int.from_bytes(b[4:8], 'little')
    keys = {}
    for o in range(8, 8 + size, 12):
        keys[b[o + 4:o + 12].split(b'\0')[0].decode('latin-1')] = int.from_bytes(b[o:o + 4], 'little')
    base = b.find(b'TDAT', 8 + size) + 8

    def text(off):
        q = base + off
        end = q
        while end + 1 < len(b) and b[end:end + 2] != b'\0\0':
            end += 2
        return b[q:end].decode('utf-16-le', 'replace').strip()
    titles = {}
    for i in range(1, 25):
        if f'LVL_{i}' in keys:
            second = text(keys[f'LVL_{i}A']) if f'LVL_{i}A' in keys else '-'
            titles[i] = (text(keys[f'LVL_{i}']) + ('' if second == '-' else ' ' + second)).upper()
    return titles


def scene_progress():
    """(the furthest story scene (1-20) among the player's saves, the scenes completed
    in any of them): each save starts with its scene's title in UTF-16 at byte 16 and
    keeps a 176-byte record per scene from byte 228 whose first word is 1 once the
    scene is completed (tools/card_unlock.py)."""
    titles = gxt_titles(p('recomp', 'game', 'GLOBAL', 'GAME.GXT'))
    best, completed = 0, set()
    for save in glob.glob(p('recomp', 'game', 'mc0', '*', 'MANHUNT*.SAV')):
        with open(save, 'rb') as f:
            data = f.read()
        title = data[16:112].decode('utf-16-le', 'ignore').split('\0')[0].strip().upper()
        for i in range(1, 21):
            if titles.get(i) == title:
                best = max(best, i)
        if len(data) >= 228 + 176 * 20:
            completed |= {j + 1 for j in range(20) if int.from_bytes(data[228 + 176 * j:232 + 176 * j], 'little') == 1}
    return best, completed


scene_now, scenes_completed = scene_progress()
scene_rows = ([{'scene': i, 'status': 'played' if i < scene_now or i in scenes_completed
                else 'current' if i == scene_now else 'ahead'}
               for i in range(1, 21)] if scene_now else [])
milestone_rows = [{'order': i + 1, 'area': m['area'], 'milestone': m['milestone'], 'status': m['status'],
                   'when': m.get('when', ''),
                   'before': m.get('before', ''),
                   'after': m.get('after', '').replace('{played}', str(max(scene_now - 1, 0)))
                                              .replace('{current}', str(scene_now)),
                   'needs': m.get('needs', '')}
                  for i, m in enumerate(notes.get('milestones', []))]
spot_rows = [{'order': i + 1, **sp} for i, sp in enumerate(notes.get('spots', []))]

def perf_rows_from(notes):
    """3D unit time per game frame per route, for the builds notes.json names
    (perf: {routes: [[id, name]], builds: [[label, name]]}), from tools/perf.py
    results (recomp/perf/LABEL/ROUTE.json): Mac ms (p50), PS2 ms (p50), ratio."""
    spec = notes.get('perf', {})
    rows = []
    for route, route_name in spec.get('routes', []):
        for label, build_name in spec.get('builds', []):
            path = p('recomp', 'perf', label, f'{route}.json')
            try:
                r = json.load(open(path))
            except (FileNotFoundError, json.JSONDecodeError):
                continue
            vu1 = r.get('vu1') or {}
            if not vu1.get('mac_ms'):
                continue
            rows.append({'route': route_name, 'build': build_name, 'mac_ms': vu1['mac_ms'][0],
                         'ps2_ms': vu1['ps2_ms'][0], 'ratio': vu1['ratio'], 'cores': r.get('cores')})
    return rows


perf_rows = perf_rows_from(notes)


LEVEL_MARKERS = ('Untextured polys in this level', 'JURY_T')
LEVEL_DRAWN_FROM = datetime.datetime(2026, 11, 24, 12, 0, tzinfo=datetime.timezone.utc)


def run_speed(name):
    """Game speed near the end of one run: emulated vsyncs per second of host time
    (59.94 = 100%). Logs since 25 Nov 2026 give the host time (t=); older ones only
    count window frames, which then ran at 60 a second."""
    text = read(p('recomp', name))
    rows = re.findall(r'\[run:tick\] tick=(\d+)(?: t=([\d.]+))? .*? vsync=(\d+)', text)
    if rows and rows[-1][1]:
        ticks = [(float(t) * 59.94, int(v)) for _, t, v in rows if t]
    else:
        ticks = [(int(n), int(v)) for n, _, v in rows]
    if len(ticks) < 8:
        return None
    tail = ticks[-max(5, len(ticks) // 5):]
    (t0, v0), (t1, v1) = tail[0], tail[-1]
    if t1 <= t0:
        return None
    in_level = any(m in text for m in LEVEL_MARKERS) and ticks[-1][1] >= 4500
    # Until the square-root fix (24 Nov, 13:00 CET) the level was not fully drawn, so
    # those runs did less work than real gameplay and their speed is not comparable.
    at = datetime.datetime.fromtimestamp(os.path.getmtime(p('recomp', name)), datetime.timezone.utc)
    return {'run': name[:-4], 'at': at.strftime('%Y-%m-%dT%H:%M:%SZ'),
            'speed_pct': round(100 * (v1 - v0) / (t1 - t0), 1),
            'phase': 'level' if in_level else 'boot and menus',
            # Checker runs (PS2X_VU1AOT_CHECK) run every block twice on purpose.
            'drawn': in_level and at >= LEVEL_DRAWN_FROM and '[vu1aot] checked' not in text,
            'last_vsync': ticks[-1][1]}


run_logs = [f for f in os.listdir(p('recomp')) if re.fullmatch(r'(boot|play)[_a-z0-9]*\.log', f)]
speed_rows = [r for r in (run_speed(f) for f in run_logs) if r]
speed_rows.sort(key=lambda r: r['at'])


def profile_split(path):
    """Self time per part of the runtime on the game thread, from a macOS `sample` profile."""
    import gzip
    with gzip.open(path, 'rt', errors='replace') as f:
        lines = f.read().split('\n')
    start = next((i for i, l in enumerate(lines) if 'Thread_' in l and 'GameThread' in l), None)
    if start is None:
        return []
    end = start + 1
    while end < len(lines) and not re.match(r'^    \d+ Thread_', lines[end]):
        end += 1
    nodes = []
    for l in lines[start + 1:end]:
        m = re.match(r'^([ +!:|]*)(\d+) (.*?)  \(in ', l)
        if m:
            nodes.append((len(m.group(1)), int(m.group(2)), re.sub(r'\(.*', '', m.group(3))))

    def part(fn):
        if fn.startswith('VU1Interpreter') or 'Vu1Aot' in fn:
            return 'Vector unit (VU1)'
        if fn.startswith(('GSCpuBackend', 'GS::', 'GSMem', 'GsAsync')):
            return 'Drawing (GS)'
        if fn.startswith('EeScheduler'):
            return 'CPU scheduler'
        if fn.startswith('ps2x::iop') or 'IopRpc' in fn or fn.startswith('Iop'):
            return 'I/O processor (IOP)'
        if fn.startswith(('FUN_', 'entry_')):
            return 'Game code (translated)'
        if fn.startswith(('__psynch', 'semaphore_', '_pthread_cond', '__ulock', 'mach_msg', '__semwait')):
            return 'Waiting'
        return 'Other runtime'

    totals = collections.Counter()
    for i, (depth, count, fn) in enumerate(nodes):
        children = 0
        for j in range(i + 1, len(nodes)):
            if nodes[j][0] <= depth:
                break
            if nodes[j][0] == depth + 2:
                children += nodes[j][1]
        totals[part(fn)] += count - children
    whole = sum(totals.values()) or 1
    label = os.path.basename(path).split('.')[0]
    return [{'profile': label, 'part': k, 'samples': v, 'share_pct': round(100 * v / whole, 1)}
            for k, v in totals.most_common()]


profiles = sorted(glob.glob(p('recomp', 'profiles', '*.sample.txt.gz')), key=os.path.getmtime)
split_rows = profile_split(profiles[-1]) if profiles else []

with open(SELF) as f:
    own_code = f.read()
now = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
meta = [
    {'label': 'recomp_stats.py', 'value': own_code, 'type': 'code', 'lang': 'python'},
    {'label': 'Input', 'value': 'recomp/analyzer.log, recomp/recomp.log, recomp/ghidra/*.toml, '
                                'recomp/ghidra/recomp.log, recomp/build_runner.log, generated C++ folders, '
                                'run logs recomp/boot*.log, recomp/dashboard/notes.json, recomp/profiles/*.sample.txt.gz, '
                                'the memory card saves (scene reached, matched against the scene titles in GAME.GXT)'},
    {'label': 'Generated', 'value': now},
]
os.makedirs(OUT, exist_ok=True)
for name, rows in (('stages', stage_rows), ('metrics', metrics_rows), ('maps', maps_rows), ('errors', error_rows),
                   ('current', current_rows), ('backlog', backlog_rows), ('changes', change_rows), ('speed', speed_rows),
                   ('timesplit', split_rows), ('milestones', milestone_rows), ('spots', spot_rows),
                   ('scenes', scene_rows), ('perf', perf_rows)):
    with open(os.path.join(OUT, f'{name}.json'), 'w') as f:
        json.dump({'rows': rows, 'meta': meta}, f, indent=1)
print(f'{now}: {sum(r["status"] == "done" for r in stage_rows)}/{len(stage_rows)} steps done, '
      f'map {metrics_rows[0]["map"]}, {current["unhandled_instructions"]} unhandled instructions')
