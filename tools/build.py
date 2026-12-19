#!/usr/bin/env python3
"""Builds the recompiled Manhunt on macOS, Windows or Linux, skipping the steps
that are done already:

    python tools/build.py              everything not done yet
    python tools/build.py --translate  translate the game program again (after an
                                       engine update), then build
    python tools/build.py --textures   also step 7: the upscaled textures
    python tools/build.py --check      only report what is there and what is missing

1. the engine: PS2Recomp in this folder (upstream e563698 + patches/ps2recomp-manhunt.patch)
2. the disc: Manhunt.iso unpacked into recomp/game, the program into extracted/ps2
3. the game program translated to C++ (needs recomp/ghidra/manhunt_functions_fixed.csv)
4. the 3D unit's programs rebuilt from the game program (tools/vu1_recipe.txt says
   where they are) and translated to C++ (tools/vu1_aot.py); seconds, so every time
5. the game built (ps2EntryRunner)
6. the play copy (recomp/play) that tools/launch.py starts, and a starter:
   Manhunt.bat (Windows) or manhunt.desktop (Linux); macOS: tools/make_app.sh
7. with --textures: every texture taken out of the game's files and the ones without
   a picture yet upscaled 4 times (tools/textures.py extract, upscale --only-new),
   with Upscayl (https://upscayl.org) if it is installed

Everything printed also goes to recomp/build.log: send that file when a step fails.

Windows: Visual Studio 2022 or its Build Tools, with "Desktop development with C++",
"C++ Clang tools for Windows" and "C++ CMake tools for Windows" (see the README).
The build runs in its developer environment (found with vswhere) with clang-cl and
Ninja. Linux: clang (or gcc), cmake, ninja, pkg-config, the FFmpeg, X11 and OpenGL
development packages (see the README).
"""
import datetime
import filecmp
import os
import platform
import shutil
import subprocess
import sys

import vs_env

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENGINE = os.path.join(ROOT, 'PS2Recomp')
BUILD = os.path.join(ENGINE, 'out', 'build')
GAME = os.path.join(ROOT, 'recomp', 'game')
ISO = os.path.join(ROOT, 'Manhunt.iso')
ELF_IN_GAME = os.path.join(GAME, 'SLUS_208.27')
ELF = os.path.join(ROOT, 'extracted', 'ps2', 'SLUS_208.27')
CONFIG = os.path.join(ROOT, 'recomp', 'ghidra', 'manhunt_merged.toml')
FUNCTION_MAP = os.path.join(ROOT, 'recomp', 'ghidra', 'manhunt_functions_fixed.csv')
TRANSLATED = os.path.join(ROOT, 'recomp', 'ghidra', 'output')
RUNNER_SRC = os.path.join(ENGINE, 'ps2xRuntime', 'src', 'runner')
RUNTIME_INCLUDE = os.path.join(ENGINE, 'ps2xRuntime', 'include')
VU1_AOT = os.path.join(ENGINE, 'ps2xRuntime', 'src', 'lib', 'vu', 'aot')
PLAY = os.path.join(ROOT, 'recomp', 'play')
UPSTREAM = 'https://github.com/ran-j/ps2recomp.git'
UPSTREAM_COMMIT = 'e563698'
PATCH = os.path.join(ROOT, 'patches', 'ps2recomp-manhunt.patch')

WINDOWS = sys.platform == 'win32'
MAC = sys.platform == 'darwin'
EXE = '.exe' if WINDOWS else ''
LOG_PATH = os.path.join(ROOT, 'recomp', 'build.log')


class Log:
    """Prints and keeps everything in recomp/build.log."""

    def __init__(self):
        os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
        self.file = open(LOG_PATH, 'a', encoding='utf-8', errors='replace')
        self.say(f'--- tools/build.py {" ".join(sys.argv[1:])} on {platform.platform()}, '
                 f'Python {platform.python_version()}, {datetime.datetime.now():%Y-%m-%d %H:%M}')

    def say(self, text=''):
        print(text, flush=True)
        self.file.write(text + '\n')
        self.file.flush()

    def raw(self, text):
        sys.stdout.write(text)
        sys.stdout.flush()
        self.file.write(text)


LOG = None


def fail(message):
    LOG.say('')
    LOG.say('STOPPED: ' + message)
    LOG.say(f'(the whole output is in {os.path.relpath(LOG_PATH, ROOT)})')
    sys.exit(1)


def run(cmd, env=None, cwd=ROOT, check=True, quiet=False):
    """Runs a command, its output into the log as it comes. The program is looked
    up on the given environment's PATH (Windows looks only at this process's)."""
    if env is not None and not os.path.isabs(cmd[0]):
        found = shutil.which(cmd[0], path=env.get('PATH'))
        if found:
            cmd = [found] + list(cmd[1:])
    LOG.say('$ ' + ' '.join(f'"{c}"' if ' ' in c else c for c in cmd))
    proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding='utf-8', errors='replace')
    tail = []
    for line in proc.stdout:
        if not quiet:
            LOG.raw(line)
        else:
            LOG.file.write(line)
        tail = (tail + [line])[-40:]
    code = proc.wait()
    if check and code != 0:
        if quiet:
            LOG.raw(''.join(tail))
        fail(f'{os.path.basename(cmd[0])} ended with code {code}')
    return code


# ---- steps ---------------------------------------------------------------------

def tool_env():
    """(environment, cmake configure options) for this system."""
    if WINDOWS:
        try:
            vs_path, env = vs_env.visual_studio()
            compiler = vs_env.clang_cl(vs_path)
        except vs_env.Missing as missing:
            fail(str(missing))
        for tool in ('cmake', 'ninja'):
            if not shutil.which(tool, path=env.get('PATH')):
                fail(f'{tool} is missing from the Visual Studio environment: add "C++ CMake tools for Windows"')
        LOG.say(f'Visual Studio: {vs_path}')
        LOG.say(f'compiler: {compiler}')
        return env, ['-G', 'Ninja', f'-DCMAKE_C_COMPILER={compiler}', f'-DCMAKE_CXX_COMPILER={compiler}']
    env = dict(os.environ)
    for tool in ('cmake', 'git'):
        if not shutil.which(tool):
            fail(f'{tool} is missing: see the README')
    options = ['-G', 'Ninja'] if shutil.which('ninja') else []
    if not MAC and 'CC' not in env and shutil.which('clang') and shutil.which('clang++'):
        options += ['-DCMAKE_C_COMPILER=clang', '-DCMAKE_CXX_COMPILER=clang++']
    return env, options


def step_engine():
    if os.path.isdir(os.path.join(ENGINE, 'ps2xRuntime')):
        LOG.say('1. engine: PS2Recomp is there')
        return
    LOG.say('1. engine: getting PS2Recomp and applying this project\'s changes')
    if not shutil.which('git'):
        fail('git is missing: see the README')
    # Unix line endings, as the patch has them (Git for Windows converts by default).
    run(['git', 'clone', '-c', 'core.autocrlf=false', UPSTREAM, ENGINE])
    run(['git', '-C', ENGINE, 'checkout', UPSTREAM_COMMIT])
    run(['git', '-C', ENGINE, 'apply', '--whitespace=nowarn', PATCH])


def step_disc():
    if os.path.exists(ELF_IN_GAME) and os.path.exists(ELF):
        LOG.say('2. disc: unpacked already (recomp/game)')
        return
    if not os.path.exists(ISO):
        fail('Manhunt.iso is not in this folder: copy your disc image here as Manhunt.iso')
    LOG.say('2. disc: unpacking Manhunt.iso (a few minutes)')
    iso_tool = os.path.join(ROOT, 'tools', 'iso9660.py')
    run([sys.executable, iso_tool, ISO, 'extract-all', GAME])
    run([sys.executable, iso_tool, ISO, 'extract', '/SLUS_208.27', os.path.dirname(ELF)])


def sync_translated():
    """Copies the translated C++ into the runtime, only what changed (unchanged
    files keep their dates: the build does not recompile them)."""
    copied = 0
    targets = [(f, RUNNER_SRC) for f in os.listdir(TRANSLATED) if f.endswith('.cpp')]
    targets += [(f, RUNTIME_INCLUDE) for f in ('ps2_recompiled_functions.h', 'ps2_recompiled_stubs.h')]
    for name, dest in targets:
        source = os.path.join(TRANSLATED, name)
        target = os.path.join(dest, name)
        if os.path.exists(source) and not (os.path.exists(target) and filecmp.cmp(source, target, shallow=False)):
            shutil.copy2(source, target)
            copied += 1
    LOG.say(f'   {copied} translated files copied into the runtime')


def step_translate(env, configure, force):
    have = os.path.isdir(RUNNER_SRC) and sum(1 for f in os.listdir(RUNNER_SRC) if f.endswith('.cpp')) > 1000
    if have and not force:
        LOG.say('3. translation: done already (--translate does it again)')
        return
    if not os.path.exists(FUNCTION_MAP):
        fail(f'{os.path.relpath(FUNCTION_MAP, ROOT)} is missing: it is part of the repository '
             '(git checkout -- recomp/ghidra/manhunt_functions_fixed.csv brings it back)')
    LOG.say('3. translation: building the translator and translating the game program')
    configure_build(env, configure)
    run(['cmake', '--build', BUILD, '--target', 'ps2_recomp', '-j', str(os.cpu_count() or 4)], env=env, quiet=True)
    translator = os.path.join(BUILD, 'ps2xRecomp', 'ps2_recomp' + EXE)
    if not os.path.exists(translator):
        fail(f'the translator was not built ({translator})')
    with open(os.path.join(ROOT, 'recomp', 'recomp.log'), 'w', encoding='utf-8', errors='replace') as out:
        code = subprocess.run([translator, CONFIG], cwd=ROOT, env=env, stdout=out, stderr=subprocess.STDOUT).returncode
    if code != 0:
        fail(f'the translation ended with code {code}: see recomp/recomp.log')
    sync_translated()


def step_vu1():
    """Files whose text did not change keep their dates (the build skips them)."""
    LOG.say("4. 3D unit programs: rebuilt from the game program and translated to C++")
    code = run([sys.executable, os.path.join(ROOT, 'tools', 'vu1_aot.py'), '--recipe', VU1_AOT], check=False)
    if code == 3:
        LOG.say('   skipped: the game runs them in its interpreter (correct, but slower 3D)')
    elif code != 0:
        fail(f'tools/vu1_aot.py ended with code {code}')


def configure_build(env, configure):
    if os.path.exists(os.path.join(BUILD, 'CMakeCache.txt')):
        return
    LOG.say('   configuring the build (CMake fetches the engine\'s libraries the first time)')
    run(['cmake', '-S', ENGINE, '-B', BUILD, '-DCMAKE_BUILD_TYPE=Release'] + configure, env=env)


def runner_path():
    return os.path.join(BUILD, 'ps2xRuntime', 'ps2EntryRunner' + EXE)


def step_build(env, configure):
    LOG.say('5. building the game (the first build takes a while: ~2,400 files)')
    configure_build(env, configure)
    run(['cmake', '--build', BUILD, '--target', 'ps2EntryRunner', '-j', str(os.cpu_count() or 4)], env=env)
    if not os.path.exists(runner_path()):
        fail(f'the game was not built ({runner_path()})')


def play_copy_running():
    """Is the play copy running (it cannot be replaced then)?"""
    exe = os.path.join(PLAY, 'ps2EntryRunner' + EXE)
    if WINDOWS:
        out = subprocess.run(['tasklist', '/FI', 'IMAGENAME eq ps2EntryRunner.exe', '/FO', 'CSV', '/NH'],
                             capture_output=True, text=True).stdout
        return 'ps2EntryRunner.exe' in out
    out = subprocess.run(['ps', '-axo', 'command'], capture_output=True, text=True).stdout.splitlines()
    return any(line == exe or line.startswith(exe + ' ') for line in out)


def step_play_copy():
    LOG.say('6. the play copy (recomp/play)')
    if play_copy_running():
        fail('the game is running: close it, then run tools/build.py again')
    os.makedirs(PLAY, exist_ok=True)
    built = os.path.dirname(runner_path())
    names = ['ps2EntryRunner' + EXE]
    if WINDOWS:
        names += [f for f in os.listdir(built) if f.lower().endswith('.dll')]  # FFmpeg, staged by the build
    for name in names:
        temp = os.path.join(PLAY, name + '.new')
        shutil.copy2(os.path.join(built, name), temp)
        os.replace(temp, os.path.join(PLAY, name))
    commit = subprocess.run(['git', '-C', ENGINE, 'describe', '--always', '--dirty'], capture_output=True,
                            text=True).stdout.strip() or 'unknown'
    with open(os.path.join(PLAY, 'BUILD.txt'), 'w') as f:
        f.write(f'engine {commit}, copied {datetime.datetime.now():%Y-%m-%d %H:%M}\n')
    LOG.say(f'   engine {commit}')
    if WINDOWS:
        starter = os.path.join(ROOT, 'Manhunt.bat')
        with open(starter, 'w', newline='\r\n') as f:
            f.write('@echo off\n'
                    'rem Starts Manhunt without a console window (made by tools\\build.py).\n'
                    'start "" pyw -3 "%~dp0tools\\launch.py"\n')
        LOG.say('   starter: Manhunt.bat (double-click it to play)')
    elif not MAC:
        starter = os.path.join(ROOT, 'manhunt.desktop')
        with open(starter, 'w') as f:
            f.write('[Desktop Entry]\nType=Application\nName=Manhunt\n'
                    f'Exec={sys.executable} "{os.path.join(ROOT, "tools", "launch.py")}"\n'
                    f'Path={ROOT}\nTerminal=false\nCategories=Game;\n')
        os.chmod(starter, 0o755)
        LOG.say('   starter: manhunt.desktop (copy it to ~/.local/share/applications for the menu)')
    else:
        LOG.say('   starter: sh tools/make_app.sh makes Manhunt.app')


def step_textures():
    textures_py = os.path.join(ROOT, 'tools', 'textures.py')
    LOG.say("7. textures: taking every texture out of the game's files")
    run([sys.executable, textures_py, 'extract'])
    import textures
    if not textures.find_upscaler()[0]:
        LOG.say('   no upscaler found: install Upscayl (free, https://upscayl.org), then run '
                'tools/build.py --textures again')
        return
    LOG.say('   upscaling the textures that have no picture yet (the first time: 25 minutes on an M4 Mac, '
            '1.4 GB; Y switches them on and off while playing)')
    run([sys.executable, textures_py, 'upscale', '--only-new'])


def check():
    items = [
        ('engine (PS2Recomp)', os.path.isdir(os.path.join(ENGINE, 'ps2xRuntime'))),
        ('disc image (Manhunt.iso)', os.path.exists(ISO)),
        ('unpacked disc (recomp/game)', os.path.exists(ELF_IN_GAME)),
        ('function map (recomp/ghidra/manhunt_functions_fixed.csv)', os.path.exists(FUNCTION_MAP)),
        ('translated game program', os.path.isdir(RUNNER_SRC) and
         sum(1 for f in os.listdir(RUNNER_SRC) if f.endswith('.cpp')) > 1000),
        ('3D unit programs translated (step 4)', os.path.exists(os.path.join(VU1_AOT, 'vu1aot_index.cpp'))),
        ('built game', os.path.exists(runner_path())),
        ('play copy (recomp/play)', os.path.exists(os.path.join(PLAY, 'ps2EntryRunner' + EXE))),
        ('texture pack (recomp/textures/replace, optional)', os.path.isdir(os.path.join(ROOT, 'recomp', 'textures', 'replace'))),
    ]
    for name, ok in items:
        LOG.say(f'  {"yes" if ok else "NO "}  {name}')


def main():
    global LOG
    LOG = Log()
    if '--check' in sys.argv:
        check()
        return
    if sys.version_info < (3, 8):
        fail('Python 3.8 or newer is needed')
    step_engine()
    env, configure = tool_env()
    step_disc()
    step_translate(env, configure, '--translate' in sys.argv)
    step_vu1()
    step_build(env, configure)
    step_play_copy()
    if '--textures' in sys.argv:
        step_textures()
    LOG.say('')
    LOG.say('Done. Start the game with ' + ('Manhunt.bat' if WINDOWS else 'python3 tools/launch.py'
                                           if not MAC else 'Manhunt.app (sh tools/make_app.sh) or tools/launch.sh'))
    if '--textures' not in sys.argv and not os.path.isdir(os.path.join(ROOT, 'recomp', 'textures', 'replace')):
        LOG.say('Sharper textures (optional): install Upscayl (https://upscayl.org), then run tools/build.py --textures')


if __name__ == '__main__':
    main()
