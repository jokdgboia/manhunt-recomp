"""Windows: Visual Studio's developer environment and its clang-cl, for the C++ that
tools/build.py (the game) and tools/textures.py (the texture decoder) build."""
import os
import subprocess


class Missing(Exception):
    """A part of Visual Studio the build needs is not installed (the message says which)."""


def visual_studio():
    """(installation path, environment of its x64 developer prompt), found with vswhere."""
    vswhere = os.path.join(os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)'),
                           'Microsoft Visual Studio', 'Installer', 'vswhere.exe')
    if not os.path.exists(vswhere):
        raise Missing('Visual Studio 2022 (or its Build Tools) is not installed: see the README, "Build it on Windows"')
    path = subprocess.run([vswhere, '-latest', '-products', '*', '-requires',
                           'Microsoft.VisualStudio.Component.VC.Tools.x86.x64', '-property', 'installationPath'],
                          capture_output=True, text=True).stdout.strip()
    if not path:
        raise Missing('Visual Studio has no C++ compiler: add the "Desktop development with C++" workload')
    vcvars = os.path.join(path, 'VC', 'Auxiliary', 'Build', 'vcvars64.bat')
    if not os.path.exists(vcvars):
        raise Missing(f'{vcvars} is missing: repair the Visual Studio installation')
    # As setuptools does it: the variables vcvars64.bat sets, in UTF-16 (cmd /u).
    out = subprocess.run('cmd /u /c "{}" && set'.format(vcvars), stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT).stdout.decode('utf-16le', errors='replace')
    env = dict(os.environ)
    for line in out.splitlines():
        if '=' in line:
            key, _, value = line.partition('=')
            env[key] = value
    return path, env


def clang_cl(vs_path):
    for arch in ('x64', ''):
        candidate = os.path.join(vs_path, 'VC', 'Tools', 'Llvm', arch, 'bin', 'clang-cl.exe')
        if os.path.exists(candidate):
            return candidate
    raise Missing('clang-cl is missing: add "C++ Clang tools for Windows" in the Visual Studio Installer')
