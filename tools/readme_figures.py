#!/usr/bin/env python3
"""Figures for README.md: light and dark SVGs in docs/img/ (shown through
<picture> so GitHub picks the one that matches the reader's theme).

    python3 tools/readme_figures.py

Drawn from the project's own numbers (no game pictures): how the recompiled
game is put together, the 3D work per frame before and after the speed-up
(tools/perf.py routes), and the texture pack before and after reading the
textures from the game's files (tools/textures.py). Colours: the dataviz
reference palette (slot-1 blue for the current state, muted grey for the
earlier one; separation checked for colour-blind vision and contrast).
"""
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, 'docs', 'img')
FONT = "system-ui, -apple-system, 'Segoe UI', Helvetica, Arial, sans-serif"

THEMES = {
    'light': dict(surface='#fcfcfb', border='rgba(11,11,11,0.10)', ink='#0b0b0b', ink2='#52514e', muted='#898781',
                  grid='#e1e0d9', axis='#c3c2b7', now='#2a78d6', before='#898781', box='#f3f2ee', accent='#2a78d6'),
    'dark': dict(surface='#1a1a19', border='rgba(255,255,255,0.10)', ink='#f0efec', ink2='#c3c2b7', muted='#898781',
                 grid='#2c2c2a', axis='#383835', now='#3987e5', before='#898781', box='#242422', accent='#3987e5'),
}

# tools/perf.py, 2026-12-10: 3D (VU1) work per game frame, median ms.
SPEED = [('Opening cutscene', 17.8, 11.8, 7.7), ('Scene 2, walking', 14.4, 10.2, 6.7), ('Mall, save state', 23.6, 16.4, 10.9)]
FRAME_MS = 1000.0 / 30.0

# tools/textures.py status, 2026-12-11.
TEXTURES_REAL_BEFORE, TEXTURES_COPIES_BEFORE, TEXTURES_ALL = 1101, 2344, 2393


def esc(text):
    return text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')


def svg(width, height, t, body, title, desc):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
            f'role="img" aria-labelledby="t d" font-family="{FONT}">\n'
            f'<title id="t">{esc(title)}</title><desc id="d">{esc(desc)}</desc>\n'
            f'<rect x="0.5" y="0.5" width="{width - 1}" height="{height - 1}" rx="12" fill="{t["surface"]}" stroke="{t["border"]}"/>\n'
            + body + '</svg>\n')


def text(x, y, s, fill, size=13, weight=400, anchor='start'):
    return (f'<text x="{x:.1f}" y="{y:.1f}" fill="{fill}" font-size="{size}" font-weight="{weight}" '
            f'text-anchor="{anchor}">{esc(s)}</text>\n')


def hbar(x, y, w, h, fill, rounded_end=True):
    """A bar anchored at x (square) with a 4 px rounded data end."""
    if w <= 0:
        return ''
    r = min(4.0, h / 2, w) if rounded_end else 0.0
    return (f'<path d="M{x:.1f},{y:.1f} h{w - r:.1f} a{r},{r} 0 0 1 {r},{r} v{h - 2 * r:.1f} a{r},{r} 0 0 1 {-r},{r} '
            f'h{-(w - r):.1f} z" fill="{fill}"/>\n')


def speed_figure(t):
    W, H = 880, 340
    left, right, top = 190, 830, 112
    scale = (right - left) / 35.0
    row_h, bar_h, gap = 62, 14, 2
    b = text(32, 42, '3D work per game frame, in milliseconds (lower is better)', t['ink'], 17, 600)
    b += text(32, 66, 'Three fixed test routes, measured the same way before and after the speed-up', t['ink2'], 13)
    # Legend.
    lx = 32
    for label, fill in (('Before', t['before']), ('Now', t['now'])):
        b += f'<rect x="{lx}" y="{top - 22}" width="12" height="12" rx="3" fill="{fill}"/>\n'
        b += text(lx + 18, top - 12, label, t['ink2'], 13)
        lx += 18 + 8 * len(label) + 24
    b += f'<line x1="{lx + 6}" y1="{top - 24}" x2="{lx + 6}" y2="{top - 8}" stroke="{t["ink"]}" stroke-width="2"/>\n'
    b += text(lx + 16, top - 12, "The PS2's own time for the same work", t['ink2'], 13)
    plot_top, plot_bottom = top + 4, top + 4 + row_h * len(SPEED)
    # Grid and axis.
    for v in (0, 10, 20, 30):
        x = left + v * scale
        b += f'<line x1="{x:.1f}" y1="{plot_top}" x2="{x:.1f}" y2="{plot_bottom}" stroke="{t["grid"] if v else t["axis"]}" stroke-width="1"/>\n'
        b += text(x, plot_bottom + 20, f'{v} ms', t['muted'], 12, anchor='middle')
    fx = left + FRAME_MS * scale
    b += (f'<line x1="{fx:.1f}" y1="{plot_top - 6}" x2="{fx:.1f}" y2="{plot_bottom}" stroke="{t["ink2"]}" '
          f'stroke-width="1.5" stroke-dasharray="4 4"/>\n')
    b += text(fx - 8, plot_top + 12, 'One frame at 30 fps: 33 ms', t['ink2'], 12, anchor='end')
    for i, (name, before, now, ps2) in enumerate(SPEED):
        y0 = plot_top + i * row_h + 12
        b += text(left - 14, y0 + bar_h + 5, name, t['ink'], 13, 500, 'end')
        b += hbar(left, y0, before * scale, bar_h, t['before'])
        b += text(left + before * scale + 8, y0 + bar_h - 2, f'{before:.1f}', t['ink2'], 12)
        y1 = y0 + bar_h + gap
        b += hbar(left, y1, now * scale, bar_h, t['now'])
        b += text(left + now * scale + 8, y1 + bar_h - 2, f'{now:.1f}', t['ink'], 12, 600)
        px = left + ps2 * scale
        b += f'<line x1="{px:.1f}" y1="{y0 - 5}" x2="{px:.1f}" y2="{y1 + bar_h + 5}" stroke="{t["ink"]}" stroke-width="2"/>\n'
    desc = '; '.join(f'{n}: before {a} ms, now {c} ms, PS2 {p} ms' for n, a, c, p in SPEED)
    return svg(W, H, t, b, '3D work per game frame before and after the speed-up', desc)


def textures_figure(t):
    W, H = 880, 270
    left, right, top = 220, 830, 112
    scale = (right - left) / 4400.0
    bar_h = 22
    b = text(32, 42, 'Texture pack: upscaled pictures that can be drawn', t['ink'], 17, 600)
    b += text(32, 66, f"The game's 161 texture files hold {TEXTURES_ALL + 2:,} different textures; "
                      '2 noise effects are kept as drawn', t['ink2'], 13)
    lx = 32
    for label, fill in (('Real textures', t['now']), ('Copies of changing effects (never drawn again)', t['before'])):
        b += f'<rect x="{lx}" y="{top - 22}" width="12" height="12" rx="3" fill="{fill}"/>\n'
        b += text(lx + 18, top - 12, label, t['ink2'], 13)
        lx += 18 + int(7.2 * len(label)) + 24
    rows = [('Collected while playing', TEXTURES_REAL_BEFORE, TEXTURES_COPIES_BEFORE),
            ("Read from the game's files", TEXTURES_ALL, 0)]
    for i, (name, real, copies) in enumerate(rows):
        y = top + 18 + i * 56
        b += text(left - 14, y + bar_h - 6, name, t['ink'], 13, 500, 'end')
        w_real = real * scale
        b += hbar(left, y, w_real, bar_h, t['now'], rounded_end=copies == 0)
        if copies:
            b += hbar(left + w_real + 2, y, copies * scale - 2, bar_h, t['before'])
            b += text(left + 8, y + bar_h - 7, f'{real:,}', '#ffffff', 12, 600)
            b += text(left + w_real + 10, y + bar_h - 7, f'{copies:,}', '#ffffff', 12, 600)
            b += text(left + (real + copies) * scale + 8, y + bar_h - 7,
                      f'{100 * real / TEXTURES_ALL:.0f}% of the game', t['ink2'], 12)
        else:
            b += text(left + 8, y + bar_h - 7, f'{real:,}', '#ffffff', 12, 600)
            b += text(left + w_real + 8, y + bar_h - 7, 'every texture, each once', t['ink'], 12, 600)
    axis_y = top + 18 + 2 * 56 - 14
    b += f'<line x1="{left}" y1="{top + 8}" x2="{left}" y2="{axis_y}" stroke="{t["axis"]}"/>\n'
    for v in (0, 1000, 2000, 3000, 4000):
        x = left + v * scale
        b += text(x, axis_y + 18, f'{v:,}', t['muted'], 12, anchor='middle')
    desc = (f'Collected while playing: {TEXTURES_REAL_BEFORE} real textures and {TEXTURES_COPIES_BEFORE} copies of '
            f"changing effects. Read from the game's files: all {TEXTURES_ALL} textures.")
    return svg(W, H, t, b, 'Texture pack before and after reading the textures from the game files', desc)


def box(x, y, w, h, t, title, lines, strong=False):
    out = (f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="10" fill="{t["box"]}" '
           f'stroke="{t["accent"] if strong else t["border"]}" stroke-width="{1.5 if strong else 1}"/>\n')
    out += text(x + 14, y + 26, title, t['ink'], 14, 600)
    for i, line in enumerate(lines):
        out += text(x + 14, y + 47 + i * 18, line, t['ink2'], 12)
    return out


def arrow(x1, y1, x2, y2, t):
    return (f'<line x1="{x1}" y1="{y1}" x2="{x2 - 7}" y2="{y2}" stroke="{t["muted"]}" stroke-width="1.5"/>\n'
            f'<path d="M{x2},{y2} l-8,-4.5 v9 z" fill="{t["muted"]}"/>\n')


def pipeline_figure(t):
    W, H = 880, 470
    b = text(32, 40, 'How it works', t['ink'], 17, 600)
    b += text(32, 62, 'Translated once, ahead of time; no emulator runs while you play', t['ink2'], 13)
    # Build row.
    y, h, w = 84, 92, 188
    xs = [32, 242, 452, 662]
    steps = [('Your disc', ['The game program and', 'its data files']),
             ('PS2Recomp', ['Each game function', 'becomes a C++ function']),
             ('clang (Release, LTO)', ['Tuned with a profile', 'of real play (PGO)']),
             ('Manhunt.app', ['Native Apple Silicon', 'code, about 180 MB'])]
    for i, (title, lines) in enumerate(steps):
        b += box(xs[i], y, w, h, t, title, lines, strong=i == 3)
        if i:
            b += arrow(xs[i - 1] + w, y + h / 2, xs[i], y + h / 2, t)
    # Inside the app.
    b += text(32, 212, "Inside the app: the PS2's chips, stood in for by Mac code", t['ink'], 14, 600)
    cards = [('Main CPU (EE)', ['The translated game code']),
             ('3D vector unit (VU1)', ['Its microcode, translated', 'to C++ ahead of time too']),
             ('Graphics (GS)', ['Redrawn on the GPU, 4x', 'sharper, true widescreen']),
             ('Sound (SPU2)', ['Music, effects and', 'movie sound, 48 kHz']),
             ('I/O processor (IOP)', ['Disc, memory card,', 'controller, vibration']),
             ('Movies (IPU)', ['MPEG-2 decoded with', 'FFmpeg'])]
    cw, ch = 262, 78
    for i, (title, lines) in enumerate(cards):
        cx, cy = 32 + (i % 3) * (cw + 16), 226 + (i // 3) * (ch + 12)
        b += box(cx, cy, cw, ch, t, title, lines)
    # Texture path.
    ty = 412
    b += text(32, ty, 'Sharper textures:', t['ink'], 13, 600)
    b += text(160, ty, "161 texture files  →  decoded with the engine's own code  →  2,395 textures  →  "
                       'upscaled 4x  →  drawn instead', t['ink2'], 12)
    b += text(32, ty + 30, 'Everything is generated from your own copy of the game: this repository has the tools '
                           'and the engine changes, not the game.', t['muted'], 12)
    return svg(W, H, t, b, 'How the recompiled Manhunt is built and what runs inside it',
               'Disc to PS2Recomp to clang to a native Mac app; inside, Mac code stands in for the PS2 chips: '
               'translated main CPU code, translated VU1 microcode, GPU graphics, sound, I/O processor and movies.')


def main():
    os.makedirs(OUT, exist_ok=True)
    for name, make in (('pipeline', pipeline_figure), ('speed', speed_figure), ('textures', textures_figure)):
        for mode, theme in THEMES.items():
            path = os.path.join(OUT, f'{name}-{mode}.svg')
            with open(path, 'w') as f:
                f.write(make(theme))
            print(os.path.relpath(path, ROOT))


if __name__ == '__main__':
    main()
