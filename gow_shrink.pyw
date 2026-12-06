from __future__ import annotations

import codecs
import importlib
import importlib.util
import json
import multiprocessing
import os
import queue
import re
import subprocess
import sys
import threading
import tkinter as tk
from dataclasses import dataclass
from tkinter import filedialog, font as tkfont, messagebox

FROZEN = bool(getattr(sys, 'frozen', False))
TOOL_FLAG = '--tool'
ROOT_DIR = getattr(sys, '_MEIPASS', '') if FROZEN else os.path.dirname(os.path.abspath(__file__))
GAMES_FILE = os.path.join(ROOT_DIR, 'tool', 'games.json')
SETTINGS_FILE = os.path.join(os.path.expanduser('~'), '.gow-shrink.json')
KEYS_FILE = os.path.join(os.path.dirname(os.path.abspath(sys.executable)) if FROZEN else ROOT_DIR, 'keys.json')

C = {
    'bg': '#0e1014',
    'side': '#121419',
    'side_hover': '#181b22',
    'card': '#171a21',
    'line': '#262b36',
    'line_hover': '#353b49',
    'text': '#e8eaf0',
    'muted': '#8a92a6',
    'faint': '#5c6475',
    'accent': '#5b8cff',
    'accent_hover': '#7aa2ff',
    'accent_soft': '#1c2744',
    'ok': '#3ecf8e',
    'ok_soft': '#12352a',
    'warn': '#f5b74e',
    'warn_soft': '#3a2d14',
    'err': '#ff6b6b',
    'err_soft': '#3d1d22',
    'console': '#0a0c10',
    'button': '#262b36',
    'button_hover': '#303644',
    'disabled': '#1f232c',
    'disabled_text': '#4b5262',
}

SCALE = 1.0
SCROLL_STEP = 110
SCROLL_EASE = 0.22
SCROLL_FRAME_MS = 12


def px(v: float) -> int:
    return int(round(v * SCALE))


@dataclass(frozen=True)
class Step:
    id: str
    title: str
    text: str
    saved: str
    args: tuple[str, ...]
    requires: tuple[str, ...]
    repeat_warning: str
    choice_arg: str = ''
    choice_empty: str = ''
    choice_default: tuple[str, ...] = ()
    choice_options: tuple[tuple[str, str], ...] = ()
    choice_sizes: tuple[float, ...] = ()
    choice_always: tuple[tuple[str, str], ...] = ()
    choice_fixed: tuple[tuple[str, str], ...] = ()
    choice_single: bool = False

    def kept(self, selected) -> list[str]:
        picked = [v for v, _ in self.choice_options if v in selected]
        if self.choice_single:
            return picked[:1] or list(self.choice_default[:1]) or [self.choice_options[0][0]]
        return [v for v, _ in self.choice_always] + picked if self.choice_always else picked or [self.choice_empty]

    def fixed(self) -> list[tuple[str, str]]:
        return list(self.choice_always or self.choice_fixed)

    def saved_for(self, selected) -> str:
        if not self.choice_sizes:
            return self.saved
        kept = self.kept(selected)
        if self.choice_single:
            return f'{dict(zip((v for v, _ in self.choice_options), self.choice_sizes))[kept[0]]:.1f} GiB'
        gib = sum(size for (v, _), size in zip(self.choice_options, self.choice_sizes) if v not in kept)
        return f'{gib:.1f} GiB'

    def expand(self, selected) -> list[str]:
        out = []
        for a in self.args:
            if a != '{choices}':
                out.append(a)
                continue
            for v in self.kept(selected):
                out += [self.choice_arg, v]
        return out


def _step(s: dict) -> Step:
    c = s.get('choices') or {}
    return Step(s['id'], s['title'], s.get('text', ''), s.get('saved', ''), tuple(s['args']),
                tuple(s.get('requires', ())), s.get('repeat_warning', ''), c.get('arg', ''), c.get('empty', ''),
                tuple(c.get('default', ())), tuple((o[0], o[1]) for o in c.get('options', ())),
                tuple(float(o[2]) for o in c.get('options', ())) if all(len(o) > 2 for o in c.get('options', ()))
                else (), tuple((o[0], o[1]) for o in c.get('always', ())),
                tuple((o[0], o[1]) for o in c.get('fixed', ())), bool(c.get('single')))


@dataclass(frozen=True)
class KeySpec:
    name: str
    title: str
    size: int


@dataclass(frozen=True)
class Game:
    key: str
    name: str
    exe: str
    requires: tuple[str, ...]
    install_dirs: tuple[str, ...]
    steps: tuple[Step, ...]
    keys: tuple[KeySpec, ...] = ()


def load_games(path: str = GAMES_FILE) -> list[Game]:
    with open(path, encoding='utf-8') as f:
        raw = json.load(f)
    games = []
    for key, g in raw.items():
        app = g.get('app')
        if not app or g.get('hide'):
            continue
        steps = tuple(_step(s) for s in app.get('steps', ()))
        games.append(Game(key, app.get('name', g.get('title', key)), g['exe'], tuple(app.get('requires', ())),
                          tuple(os.path.normpath(d) for d in app.get('install_dirs', ())), steps,
                          tuple(KeySpec(k['name'], k.get('title', k['name']), int(k['bytes'])) for k in g.get('keys', ()))))
    return games


def load_keys(path: str | None = None) -> dict:
    try:
        with open(path or KEYS_FILE, encoding='utf-8') as f:
            data = json.load(f)
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        raise ValueError('the top level is not an object')
    return data


def save_key(game: str, name: str, value: str, path: str | None = None) -> None:
    path = path or KEYS_FILE
    data = load_keys(path)
    entry = data.get(game) if isinstance(data.get(game), dict) else {}
    entry[name] = value
    data[game] = entry
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump({k: data[k] for k in sorted(data)}, f, indent=2)
        f.write('\n')
    os.replace(tmp, path)


def parse_hex_key(text: str, size: int) -> str | None:
    t = ''.join(text.split()).lower()
    t = t[2:] if t.startswith('0x') else t
    if len(t) != size * 2 or any(c not in '0123456789abcdef' for c in t):
        return None
    return t


def key_opens(root: str, spec: KeySpec, value: str) -> bool | None:
    if spec.name != 'aes_key':
        return None
    try:
        from tool.package import uepak
    except ImportError:
        return None
    paks = []
    for d, _, files in os.walk(root):
        paks += [os.path.join(d, f) for f in files if f.lower().endswith('.pak')]
    key = bytes.fromhex(value)
    for p in sorted(paks, key=os.path.getsize):
        try:
            pak = uepak.Pak.open(p, [key])
        except uepak.PakError as e:
            if 'none of the given keys' in str(e):
                return False
            continue
        except (OSError, ValueError, ImportError):
            continue
        if pak.index_encrypted:
            return True
    return None


def load_settings() -> dict:
    try:
        with open(SETTINGS_FILE, encoding='utf-8') as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(data: dict) -> None:
    try:
        with open(SETTINGS_FILE, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
    except OSError:
        pass


def python_exe() -> str:
    exe = sys.executable
    if os.path.basename(exe).lower() == 'pythonw.exe':
        alt = os.path.join(os.path.dirname(exe), 'python.exe')
        if os.path.isfile(alt):
            return alt
    return exe


def tool_command(args) -> list[str]:
    if FROZEN:
        return [sys.executable, TOOL_FLAG, *args]
    return [python_exe(), '-u', '-m', 'tool', *args]


def run_tool(argv: list[str]) -> int:
    for stream in (sys.stdout, sys.stderr):
        if stream is not None:
            stream.reconfigure(encoding='utf-8', errors='replace', write_through=True)
    from tool.cli import main as tool_main
    try:
        return tool_main(argv)
    except SystemExit as e:
        if isinstance(e.code, str):
            print(e.code, file=sys.stderr)
            return 1
        return e.code or 0


def missing_modules(names) -> list[str]:
    if FROZEN:
        return []
    out = []
    for spec in dict.fromkeys(names):
        module, _, package = spec.partition('=')
        if importlib.util.find_spec(module) is None:
            out.append(package or module)
    return out


def backup_count(path: str) -> int:
    try:
        with open(os.path.join(path, 'manifest.json'), encoding='utf-8') as f:
            files = json.load(f).get('files', {})
        return len(files) if isinstance(files, dict) else 0
    except (OSError, ValueError, AttributeError):
        return 0


def find_game_root(path: str, exe: str) -> str | None:
    if not path:
        return None
    d = os.path.abspath(path)
    for _ in range(5):
        if os.path.isfile(os.path.join(d, exe)):
            return d
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    return None


try:
    from PIL import Image, ImageDraw, ImageTk
except ImportError:
    Image = ImageDraw = ImageTk = None

SUPERSAMPLE = 4


@dataclass(frozen=True)
class Shape:
    kind: str
    x1: float
    y1: float
    x2: float
    y2: float
    fill: str | None = None
    outline: str | None = None
    width: float = 0
    radius: float = 0


def rrect(x1, y1, x2, y2, r, fill=None, outline=None, width=1.0) -> Shape:
    return Shape('rect', x1, y1, x2, y2, fill, outline, width if outline else 0, r)


def oval(x1, y1, x2, y2, fill=None, outline=None, width=1.0) -> Shape:
    return Shape('oval', x1, y1, x2, y2, fill, outline, width if outline else 0)


def round_rect(c: tk.Canvas, x1, y1, x2, y2, r, **kw):
    r = max(0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    pts = [x1 + r, y1, x1 + r, y1, x2 - r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y1 + r, x2, y2 - r,
           x2, y2 - r, x2, y2, x2 - r, y2, x2 - r, y2, x1 + r, y2, x1 + r, y2, x1, y2, x1, y2 - r,
           x1, y2 - r, x1, y1 + r, x1, y1 + r, x1, y1]
    return c.create_polygon(pts, smooth=True, **kw)


def _rgba(color: str) -> tuple[int, int, int, int]:
    return int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16), 255


def _shape_image(w: int, h: int, shapes: tuple[Shape, ...]):
    k = SUPERSAMPLE
    big = Image.new('RGBA', (w * k, h * k), (0, 0, 0, 0))
    d = ImageDraw.Draw(big)
    for s in shapes:
        box = [round(s.x1 * k), round(s.y1 * k), round(s.x2 * k) - 1, round(s.y2 * k) - 1]
        if box[2] <= box[0] or box[3] <= box[1]:
            continue
        kw = {'fill': _rgba(s.fill) if s.fill else None,
              'outline': _rgba(s.outline) if s.outline else None,
              'width': max(1, round(s.width * k)) if s.outline else 0}
        if s.kind == 'oval':
            d.ellipse(box, **kw)
        else:
            r = max(0, min(s.radius * k, (box[2] - box[0]) / 2, (box[3] - box[1]) / 2))
            d.rounded_rectangle(box, radius=r, **kw)
    return ImageTk.PhotoImage(big.resize((w, h), Image.BOX))


def draw_shapes(c: tk.Canvas, w: int, h: int, shapes, tag: str = 'shape') -> None:
    c.delete(tag)
    shapes = tuple(shapes)
    if w <= 0 or h <= 0 or not shapes:
        return
    if Image is None:
        for s in shapes:
            kw = {'fill': s.fill or '', 'outline': s.outline or s.fill or '', 'width': s.width or 1, 'tags': tag}
            if s.kind == 'oval':
                c.create_oval(s.x1, s.y1, s.x2 - 1, s.y2 - 1, **kw)
            else:
                round_rect(c, s.x1, s.y1, s.x2 - 1, s.y2 - 1, s.radius, **kw)
    else:
        c._shape_image = _shape_image(w, h, shapes)
        c.create_image(0, 0, image=c._shape_image, anchor='nw', tags=tag)
    c.tag_lower(tag)


class Button(tk.Canvas):
    KINDS = {
        'primary': ('accent', 'accent_hover', '#ffffff'),
        'secondary': ('button', 'button_hover', 'text'),
        'ghost': (None, 'button', 'muted'),
    }

    def __init__(self, parent, text: str, command, kind: str = 'secondary', font=None, height: int = 34,
                 min_width: int = 0):
        super().__init__(parent, bg=parent['bg'], highlightthickness=0, bd=0, cursor='hand2')
        self.text, self.command, self.kind, self.font = text, command, kind, font
        self.enabled, self.hover, self.pressed = True, False, False
        self.h, self.min_width = px(height), px(min_width)
        self._resize()
        self.bind('<Enter>', lambda _: self._set(hover=True))
        self.bind('<Leave>', lambda _: self._set(hover=False, pressed=False))
        self.bind('<ButtonPress-1>', lambda _: self._set(pressed=True))
        self.bind('<ButtonRelease-1>', self._release)
        self.bind('<Configure>', lambda _: self._draw())

    def _resize(self) -> None:
        self.configure(width=max(self.min_width, self.font.measure(self.text) + px(32)), height=self.h)

    def _set(self, **kw) -> None:
        for k, v in kw.items():
            setattr(self, k, v)
        self._draw()

    def _release(self, e) -> None:
        inside = 0 <= e.x < self.winfo_width() and 0 <= e.y < self.winfo_height()
        self._set(pressed=False)
        if inside and self.enabled and self.command:
            self.command()

    def _draw(self) -> None:
        self.delete('all')
        w, h = self.winfo_width(), self.winfo_height()
        base, hover, fg = self.KINDS[self.kind]
        if not self.enabled:
            fill, color = (C['disabled'] if base else None), C['disabled_text']
        else:
            fill = C[hover] if (self.hover or self.pressed) else (C[base] if base else None)
            color = fg if fg.startswith('#') else C[fg]
        if fill:
            draw_shapes(self, w, h, [rrect(0, 0, w, h, px(9), fill=fill)])
        self.create_text(w / 2, h / 2, text=self.text, fill=color, font=self.font)
        self.configure(cursor='hand2' if self.enabled else 'arrow')

    def set_enabled(self, enabled: bool) -> None:
        if enabled != self.enabled:
            self.enabled = enabled
            self._draw()

    def set_text(self, text: str) -> None:
        if text != self.text:
            self.text = text
            self._resize()
            self._draw()


class Card(tk.Canvas):
    def __init__(self, parent, pad: int = 20, radius: int = 14):
        super().__init__(parent, bg=parent['bg'], highlightthickness=0, bd=0, height=px(40))
        self.fill, self.outline = C['card'], C['line']
        self.pad, self.radius = px(pad), px(radius)
        self.body = tk.Frame(self, bg=self.fill)
        self.win = self.create_window(self.pad, self.pad, window=self.body, anchor='nw')
        self.bind('<Configure>', lambda _: self._draw())
        self.body.bind('<Configure>', lambda _: self._fit())

    def _fit(self) -> None:
        h = self.body.winfo_reqheight() + 2 * self.pad
        if int(float(self['height'])) != h:
            self.configure(height=h)

    def _draw(self) -> None:
        w, h = self.winfo_width(), self.winfo_height()
        draw_shapes(self, w, h, [rrect(1, 1, w - 1, h - 1, self.radius, self.fill, self.outline, SCALE)], 'bg')
        self.itemconfigure(self.win, width=max(1, w - 2 * self.pad))


class Switch(tk.Canvas):
    def __init__(self, parent, var: tk.BooleanVar, command=None):
        super().__init__(parent, bg=parent['bg'], highlightthickness=0, bd=0, width=px(40), height=px(22),
                         cursor='hand2')
        self.var, self.command = var, command
        self.bind('<Button-1>', self._toggle)
        var.trace_add('write', lambda *_: self._draw())
        self._draw()

    def _toggle(self, _=None) -> None:
        self.var.set(not self.var.get())
        if self.command:
            self.command()

    def _draw(self) -> None:
        self.delete('all')
        w, h = px(40), px(22)
        on = self.var.get()
        track = C['accent'] if on else C['line_hover']
        r = h / 2 - px(3)
        cx = w - h / 2 if on else h / 2
        draw_shapes(self, w, h, [rrect(0, 0, w, h, h / 2, fill=track),
                                 oval(cx - r, h / 2 - r, cx + r, h / 2 + r, fill='#ffffff')])


class Pill(tk.Canvas):
    STYLES = {
        'running': ('accent', 'accent_soft'),
        'done': ('ok', 'ok_soft'),
        'failed': ('err', 'err_soft'),
    }

    def __init__(self, parent, font):
        super().__init__(parent, bg=parent['bg'], highlightthickness=0, bd=0, height=px(24), width=1)
        self.font = font

    def set(self, text: str, style: str = '') -> None:
        self.delete('all')
        if not text:
            self.configure(width=1)
            return
        fg, bg = (C[k] for k in self.STYLES[style])
        w, h = self.font.measure(text) + px(22), px(24)
        self.configure(width=w)
        draw_shapes(self, w, h, [rrect(0, 0, w, h, h / 2, fill=bg)])
        self.create_text(w / 2, h / 2, text=text, fill=fg, font=self.font)


class Bar(tk.Canvas):
    def __init__(self, parent):
        super().__init__(parent, bg=parent['bg'], highlightthickness=0, bd=0, height=px(4))
        self.frac = 0.0
        self.bind('<Configure>', lambda _: self._draw())

    def set(self, frac: float) -> None:
        self.frac = max(0.0, min(1.0, frac))
        self._draw()

    def _draw(self) -> None:
        self.delete('all')
        w, h = self.winfo_width(), self.winfo_height()
        shapes = [rrect(0, 0, w, h, h / 2, fill=C['line'])]
        if self.frac > 0:
            shapes.append(rrect(0, 0, max(h, w * self.frac), h, h / 2, fill=C['accent']))
        draw_shapes(self, w, h, shapes)


class ScrollBar(tk.Canvas):
    def __init__(self, parent, target: tk.Canvas):
        super().__init__(parent, width=px(10), bg=parent['bg'], highlightthickness=0, bd=0)
        self.target = target
        self.first, self.last = 0.0, 1.0
        self.hover = False
        self.grab: tuple[int, float] | None = None
        self.bind('<Configure>', lambda _: self._draw())
        self.bind('<Enter>', lambda _: self._hover(True))
        self.bind('<Leave>', lambda _: self._hover(False))
        self.bind('<Button-1>', self._press)
        self.bind('<B1-Motion>', self._drag)
        self.bind('<ButtonRelease-1>', self._release)

    def set(self, first, last) -> None:
        self.first, self.last = float(first), float(last)
        self._draw()

    def _hover(self, on: bool) -> None:
        self.hover = on
        self._draw()

    def _thumb(self) -> tuple[float, float]:
        h = self.winfo_height()
        span = self.last - self.first
        size = max(px(24), span * h)
        top = self.first / max(1e-9, 1 - span) * (h - size) if span < 1 else 0
        return top, top + size

    def _draw(self) -> None:
        self.delete('all')
        if self.last - self.first >= 1:
            return
        w, h = self.winfo_width(), self.winfo_height()
        top, bottom = self._thumb()
        color = C['line_hover'] if self.hover or self.grab else C['line']
        inset = px(2)
        draw_shapes(self, w, h, [rrect(inset, top, w - inset, bottom, (w - 2 * inset) / 2, fill=color)])

    def _press(self, e) -> None:
        getattr(self.master, 'stop_scroll', lambda: None)()
        top, bottom = self._thumb()
        span = self.last - self.first
        if not top <= e.y <= bottom:
            self.target.yview_moveto(min(1 - span, max(0.0, e.y / max(1, self.winfo_height()) - span / 2)))
        self.grab = (e.y, self.first)

    def _drag(self, e) -> None:
        if self.grab is None:
            return
        y, first = self.grab
        span = self.last - self.first
        top, bottom = self._thumb()
        track = max(1.0, self.winfo_height() - (bottom - top))
        self.target.yview_moveto(min(1 - span, max(0.0, first + (e.y - y) / track * (1 - span))))

    def _release(self, _) -> None:
        self.grab = None
        self._draw()


class ScrollList(tk.Frame):
    def __init__(self, parent, bg: str | None = None, fill: bool = False):
        bg = bg or parent['bg']
        super().__init__(parent, bg=bg)
        self.fill = fill
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.canvas.grid(row=0, column=0, sticky='nsew')
        self.bar = ScrollBar(self, self.canvas)
        self.bar.grid(row=0, column=1, sticky='ns', padx=(0, px(2)))
        self.canvas.configure(yscrollcommand=self.bar.set)
        self.inner = tk.Frame(self.canvas, bg=bg)
        self.win = self.canvas.create_window(0, 0, window=self.inner, anchor='nw')
        self.canvas.bind('<Configure>', lambda _: self._region())
        self.inner.bind('<Configure>', lambda _: self._region())
        self.bind_all('<MouseWheel>', self._wheel, add='+')
        self.shape = (0, 0, 0)
        self.target: float | None = None
        self.anim = None
        if fill:
            self.after(200, self._watch)

    def _watch(self) -> None:
        self._region()
        self.after(200, self._watch)

    def _region(self) -> None:
        w, h = self.canvas.winfo_width(), self.canvas.winfo_height()
        need = self.inner.winfo_reqheight()
        if (w, h, need) == self.shape:
            return
        self.shape = (w, h, need)
        self.canvas.itemconfigure(self.win, width=w)
        if self.fill:
            self.canvas.itemconfigure(self.win, height=max(h, need))
        self.canvas.configure(scrollregion=(0, 0, w, max(h, need) if self.fill else need))
        if need <= h:
            self.target = None
            self.canvas.yview_moveto(0)

    def _wheel(self, e) -> None:
        w = self.winfo_containing(e.x_root, e.y_root)
        while w is not None and w is not self:
            if isinstance(w, tk.Text):
                return
            w = w.master
        if w is self and self.inner.winfo_reqheight() > self.canvas.winfo_height():
            top = self._limit()
            start = self.target if self.target is not None else self.canvas.canvasy(0)
            self.target = min(top, max(0.0, start - e.delta / 120 * px(SCROLL_STEP)))
            if self.anim is None:
                self.anim = self.after(0, self._tick)

    def _limit(self) -> float:
        return max(0.0, float(self.shape[2] if not self.fill else max(self.shape[1], self.shape[2]))
                   - self.canvas.winfo_height())

    def _tick(self) -> None:
        self.anim = None
        if self.target is None:
            return
        total = max(1.0, self._limit() + self.canvas.winfo_height())
        cur = self.canvas.canvasy(0)
        diff = self.target - cur
        if abs(diff) < 1:
            self.canvas.yview_moveto(self.target / total)
            self.target = None
            return
        step = diff * SCROLL_EASE
        if abs(step) < 1:
            step = 1 if diff > 0 else -1
        self.canvas.yview_moveto((cur + step) / total)
        self.anim = self.after(SCROLL_FRAME_MS, self._tick)

    def stop_scroll(self) -> None:
        self.target = None


class NavItem(tk.Frame):
    def __init__(self, parent, game: Game, fonts, on_click):
        super().__init__(parent, bg=C['side'], cursor='hand2')
        self.game = game
        self.selected = self.hover = False
        self.bar = tk.Frame(self, bg=C['side'], width=px(3))
        self.bar.pack(side='left', fill='y')
        self.inner = tk.Frame(self, bg=C['side'], padx=px(14), pady=px(10))
        self.inner.pack(side='left', fill='both', expand=True)
        self.inner.columnconfigure(0, weight=1)
        self.name = tk.Label(self.inner, text=game.name, font=fonts['nav'], fg=C['muted'], bg=C['side'],
                             anchor='w')
        self.name.grid(row=0, column=0, sticky='ew')
        self.sub = tk.Label(self.inner, text='', font=fonts['tiny'], fg=C['faint'], bg=C['side'], anchor='w')
        self.sub.grid(row=1, column=0, sticky='ew')
        self.dot = tk.Canvas(self.inner, width=px(8), height=px(8), bg=C['side'], highlightthickness=0, bd=0)
        self.dot.grid(row=0, column=1, rowspan=2, padx=(px(8), 0))
        for w in (self, self.bar, self.inner, self.name, self.sub, self.dot):
            w.bind('<Button-1>', lambda _: on_click(game.key))
            w.bind('<Enter>', lambda _: self._hover(True))
            w.bind('<Leave>', lambda _: self._hover(False))

    def _hover(self, on: bool) -> None:
        self.hover = on
        self._paint()

    def update_state(self, selected: bool, sub: str, dot: str) -> None:
        self.selected = selected
        self.sub.configure(text=sub)
        s = px(8)
        draw_shapes(self.dot, s, s, [oval(0, 0, s, s, fill=C[dot])])
        self._paint()

    def _paint(self) -> None:
        bg = C['accent_soft'] if self.selected else (C['side_hover'] if self.hover else C['side'])
        for w in (self, self.inner, self.name, self.sub, self.dot):
            w.configure(bg=bg)
        self.bar.configure(bg=C['accent'] if self.selected else bg)
        self.name.configure(fg=C['text'] if self.selected or self.hover else C['muted'])


class App:
    def __init__(self, root: tk.Tk, games: list[Game]):
        self.root = root
        self.games = {g.key: g for g in games}
        families = set(tkfont.families(root))
        text = 'Segoe UI Variable Text' if 'Segoe UI Variable Text' in families else 'Segoe UI'
        display = 'Segoe UI Variable Display' if 'Segoe UI Variable Display' in families else text
        mono = 'Cascadia Mono' if 'Cascadia Mono' in families else 'Consolas'
        self.f = {
            'base': tkfont.Font(root, family=text, size=10),
            'small': tkfont.Font(root, family=text, size=9),
            'tiny': tkfont.Font(root, family=text, size=8),
            'bold': tkfont.Font(root, family=text, size=10, weight='bold'),
            'nav': tkfont.Font(root, family=text, size=10, weight='bold'),
            'step': tkfont.Font(root, family=text, size=11, weight='bold'),
            'brand': tkfont.Font(root, family=display, size=15, weight='bold'),
            'title': tkfont.Font(root, family=display, size=20, weight='bold'),
            'section': tkfont.Font(root, family=text, size=8, weight='bold'),
            'mono': tkfont.Font(root, family=mono, size=9),
        }
        root.configure(bg=C['bg'])

        s = load_settings()
        saved_dirs = s.get('dirs') if isinstance(s.get('dirs'), dict) else {}
        self.dirs = {g.key: saved_dirs.get(g.key) or self._autodetect(g) for g in games}
        first = s.get('game') if s.get('game') in self.games else games[0].key
        self.game = tk.StringVar(value=first)
        self.use_backup = tk.BooleanVar(value=bool(s.get('backup', False)))
        self.backup_dir = s.get('backup_dir', '')
        self.status = {(g.key, st.id): 'idle' for g in games for st in g.steps}
        saved_choices = s.get('choices') if isinstance(s.get('choices'), dict) else {}
        self.choices: dict[str, set[str]] = {}
        for g in games:
            for st in g.steps:
                if st.choice_options:
                    key = f'{g.key}/{st.id}'
                    got = saved_choices.get(key)
                    valid = {v for v, _ in st.choice_options}
                    self.choices[key] = set(got) & valid if isinstance(got, list) else set(st.choice_default)

        self.proc: subprocess.Popen | None = None
        self.running: tuple[str, str] | None = None
        self.on_done = None
        self.out_queue: queue.Queue = queue.Queue()
        self.rows: dict[str, dict] = {}
        self.key_checks: dict[tuple[str, str, str], bool | None] = {}
        self.nav: dict[str, NavItem] = {}
        self.console_open = True

        root.columnconfigure(1, weight=1)
        root.rowconfigure(0, weight=1)
        self._sidebar()
        self._content()

        self.game.trace_add('write', lambda *_: self._refresh())
        self._refresh()
        root.protocol('WM_DELETE_WINDOW', self._close)
        root.after(50, self._poll)

    def _autodetect(self, g: Game) -> str:
        return next((d for d in g.install_dirs if find_game_root(d, g.exe) == d), '')

    def _label(self, parent, text='', font='base', fg='text', **kw) -> tk.Label:
        return tk.Label(parent, text=text, font=self.f[font], fg=C[fg], bg=parent['bg'], **kw)

    def _wrap(self, label: tk.Label) -> tk.Label:
        label.bind('<Configure>', lambda e: label.configure(wraplength=max(1, e.width)))
        return label

    def _sidebar(self) -> None:
        side = tk.Frame(self.root, bg=C['side'], width=px(250))
        side.grid(row=0, column=0, sticky='ns')
        side.grid_propagate(False)
        side.columnconfigure(0, weight=1)
        side.rowconfigure(3, weight=1)
        tk.Frame(self.root, bg=C['line'], width=1).grid(row=0, column=0, sticky='nse')
        head = tk.Frame(side, bg=C['side'], padx=px(20), pady=px(22))
        head.grid(row=0, column=0, sticky='ew')
        self._label(head, 'gow-shrink', 'brand').pack(anchor='w')
        self._label(head, 'Install size reduction', 'small', 'faint').pack(anchor='w')
        self._label(side, 'GAMES', 'section', 'faint').grid(row=1, column=0, sticky='w', padx=px(20),
                                                            pady=(px(6), px(6)))
        box = tk.Frame(side, bg=C['console'], highlightthickness=1, highlightbackground=C['line'],
                       highlightcolor=C['accent'], padx=px(10), pady=px(6))
        box.grid(row=2, column=0, sticky='ew', padx=px(16), pady=(0, px(10)))
        self.search = tk.StringVar()
        self.search_entry = tk.Entry(box, textvariable=self.search, font=self.f['small'], bg=C['console'],
                                     fg=C['text'], insertbackground=C['text'], relief='flat', bd=0,
                                     highlightthickness=0)
        self.search_entry.pack(fill='x')
        self.search_hint = tk.Label(box, text='Search games', font=self.f['small'], fg=C['faint'],
                                    bg=C['console'], anchor='w', cursor='xterm', bd=0, padx=0, pady=0)
        self.search_hint.place(x=0, rely=0.5, anchor='w')
        self.search_hint.bind('<Button-1>', lambda _: self.search_entry.focus_set())
        self.search_entry.bind('<Escape>', lambda _: self.search.set(''))
        self.search.trace_add('write', lambda *_: self._refresh_nav())
        self.nav_list = ScrollList(side)
        self.nav_list.grid(row=3, column=0, sticky='nsew', pady=(0, px(12)))
        foot = tk.Frame(side, bg=C['side'], padx=px(20), pady=px(14))
        foot.grid(row=4, column=0, sticky='ew')
        self.count_label = self._label(foot, '', 'tiny', 'faint')
        self.count_label.pack(anchor='w')

    def _content(self) -> None:
        pane = tk.Frame(self.root, bg=C['bg'])
        pane.grid(row=0, column=1, sticky='nsew')
        pane.columnconfigure(0, weight=1)
        pane.rowconfigure(1, weight=1)
        scroll = ScrollList(pane, bg=C['bg'], fill=True)
        scroll.grid(row=1, column=0, sticky='nsew')
        main = tk.Frame(scroll.inner, bg=C['bg'], padx=px(32))
        main.pack(fill='both', expand=True, pady=(0, px(26)))
        main.columnconfigure(0, weight=1)
        main.rowconfigure(5, weight=1)
        self.main = main

        head = tk.Frame(pane, bg=C['bg'], padx=px(32))
        head.grid(row=0, column=0, sticky='ew', pady=(px(26), 0), padx=(0, px(12)))
        head.columnconfigure(0, weight=1)
        self.title = self._label(head, '', 'title', anchor='w')
        self.title.grid(row=0, column=0, sticky='w')
        self.exe_label = self._label(head, '', 'small', 'faint')
        self.exe_label.grid(row=0, column=1, sticky='e')

        folder = Card(main, pad=16)
        folder.grid(row=1, column=0, sticky='ew', pady=(px(16), 0))
        b = folder.body
        b.columnconfigure(1, weight=1)
        self.folder_dot = tk.Canvas(b, width=px(10), height=px(10), bg=b['bg'], highlightthickness=0, bd=0)
        self.folder_dot.grid(row=0, column=0, rowspan=2, padx=(px(2), px(14)))
        self.folder_state = self._label(b, '', 'bold', anchor='w')
        self.folder_state.grid(row=0, column=1, sticky='ew')
        self.folder_path = self._wrap(self._label(b, '', 'small', 'muted', anchor='w', justify='left'))
        self.folder_path.grid(row=1, column=1, sticky='ew')
        self.folder_button = Button(b, 'Change folder', self._choose_dir, 'secondary', self.f['small'], height=30)
        self.folder_button.grid(row=0, column=2, rowspan=2, padx=(px(12), 0))
        self.key_button = Button(b, 'Enter key', self._key_dialog, 'primary', self.f['small'], height=30)
        self.key_button.grid(row=0, column=3, rowspan=2, padx=(px(8), 0))

        sec = tk.Frame(main, bg=C['bg'])
        sec.grid(row=2, column=0, sticky='ew', pady=(px(24), px(10)))
        self._label(sec, 'STEPS', 'section', 'faint').pack(side='left')
        self._label(sec, 'Run each step once, then start the game to check it.', 'small', 'faint').pack(side='right')
        self.steps_card = Card(main)
        self.steps_card.grid(row=3, column=0, sticky='ew')
        sb = self.steps_card.body
        sb.columnconfigure(1, weight=1)
        sb.columnconfigure(2, minsize=px(104))
        sb.columnconfigure(3, minsize=px(84))

        opt = Card(main, pad=16)
        opt.grid(row=4, column=0, sticky='ew', pady=(px(14), 0))
        ob = opt.body
        ob.columnconfigure(1, weight=1)
        Switch(ob, self.use_backup, self._update_backup).grid(row=0, column=0, rowspan=2, padx=(0, px(14)))
        self._label(ob, 'Keep the original files', 'bold').grid(row=0, column=1, sticky='w')
        self.backup_label = self._wrap(self._label(ob, '', 'small', 'muted', anchor='w', justify='left'))
        self.backup_label.grid(row=1, column=1, sticky='ew')
        self.backup_button = Button(ob, 'Choose folder', self._choose_backup, 'ghost', self.f['small'], height=28)
        self.backup_button.grid(row=0, column=2, rowspan=2, padx=(px(10), 0))
        self.restore_all_button = Button(ob, 'Restore all', self._restore_all, 'secondary', self.f['small'], height=28)
        self.restore_all_button.grid(row=0, column=3, rowspan=2, padx=(px(8), 0))

        out = tk.Frame(main, bg=C['bg'])
        out.grid(row=5, column=0, sticky='nsew', pady=(px(16), 0))
        out.columnconfigure(0, weight=1)
        out.rowconfigure(1, weight=1)
        bar = tk.Frame(out, bg=C['bg'])
        bar.grid(row=0, column=0, sticky='ew', pady=(0, px(6)))
        self.status_label = self._label(bar, 'Ready', 'small', 'muted')
        self.status_label.pack(side='left')
        self.console_button = Button(bar, 'Hide output', self._toggle_console, 'ghost', self.f['small'], height=26)
        self.console_button.pack(side='right')
        self.stop_button = Button(bar, 'Stop', self._stop, 'ghost', self.f['small'], height=26)
        self.console = tk.Frame(out, bg=C['console'], highlightthickness=1, highlightbackground=C['line'])
        self.console.grid(row=1, column=0, sticky='nsew')
        self.log = tk.Text(self.console, height=8, wrap='word', font=self.f['mono'], bg=C['console'],
                           fg='#c9cfdc', insertbackground='#c9cfdc', relief='flat', bd=0, highlightthickness=0,
                           padx=px(14), pady=px(10), state='disabled', selectbackground='#2a3142')
        self.log.pack(fill='both', expand=True)
        for tag, color in (('cmd', 'accent_hover'), ('ok', 'ok'), ('fail', 'err'), ('dim', 'faint')):
            self.log.tag_configure(tag, foreground=C[color])
        self._update_backup()

    def _ready(self, g: Game) -> bool:
        return find_game_root(self.dirs.get(g.key, ''), g.exe) is not None

    def _refresh(self) -> None:
        self._refresh_nav()
        self._refresh_header()
        self._build_steps()
        self._update_buttons()
        self._save()

    def _refresh_nav(self) -> None:
        query = self.search.get().strip().casefold()
        if query:
            self.search_hint.place_forget()
        else:
            self.search_hint.place(x=0, rely=0.5, anchor='w')
        everything = list(self.games.values())
        order = [g for g in everything if not query or query in f'{g.name} {g.exe} {g.key}'.casefold()]
        for g in everything:
            item = self.nav.get(g.key)
            if item is None:
                item = self.nav[g.key] = NavItem(self.nav_list.inner, g, self.f, self._select)
            item.pack_forget()
        total = len(everything)
        self.count_label.configure(text=f'{len(order)} of {total} supported games' if query
                                   else f'{total} supported games')
        for g in order:
            self.nav[g.key].pack(fill='x', padx=px(10), pady=px(1))
            done = sum(self.status[(g.key, st.id)] == 'done' for st in g.steps)
            if not self.dirs.get(g.key):
                sub, dot = 'Folder not set', 'faint'
            elif not self._ready(g):
                sub, dot = f'{g.exe} not found', 'err'
            elif not self._key_ok(g):
                sub, dot = 'Key needed', 'warn'
            else:
                sub, dot = (f'{done} of {len(g.steps)} steps done' if done else f'{len(g.steps)} steps'), 'ok'
            self.nav[g.key].update_state(g.key == self.game.get(), sub, dot)

    def _refresh_header(self) -> None:
        g = self.games[self.game.get()]
        self.title.configure(text=g.name)
        self.exe_label.configure(text=g.exe)
        d = self.dirs.get(g.key, '')
        self.folder_dot.delete('all')
        key_ok = self._key_ok(g)
        if g.keys:
            self.key_button.kind = 'secondary' if key_ok and self._ready(g) else 'primary'
            self.key_button.set_text('Key ✓' if key_ok and self._ready(g) else 'Enter key')
            self.key_button._draw()
            self.key_button.grid()
        else:
            self.key_button.grid_remove()
        if self._ready(g) and not key_ok:
            state, color = 'Game folder found · enter the key to enable the steps', 'warn'
        elif self._ready(g):
            state, color = 'Game folder found', 'ok'
        elif d:
            state, color = f'{g.exe} was not found in this folder', 'err'
        else:
            state, color = 'Choose the game folder', 'warn'
        s = px(10)
        draw_shapes(self.folder_dot, s, s, [oval(0, 0, s, s, fill=C[color])])
        self.folder_state.configure(text=state, fg=C[color] if color != 'ok' else C['text'])
        self.folder_path.configure(text=d or f'Select the folder that contains {g.exe}.')

    def _build_steps(self) -> None:
        body = self.steps_card.body
        for child in body.winfo_children():
            child.destroy()
        self.rows.clear()
        g = self.games[self.game.get()]
        r = 0
        missing = missing_modules(g.requires + tuple(n for st in g.steps for n in st.requires))
        if missing:
            note = tk.Frame(body, bg=C['warn_soft'], padx=px(14), pady=px(10))
            note.grid(row=r, column=0, columnspan=5, sticky='ew', pady=(0, px(16)))
            note.columnconfigure(0, weight=1)
            tk.Label(note, text=f'Missing Python package: {", ".join(missing)}', font=self.f['bold'],
                     fg=C['warn'], bg=note['bg']).grid(row=0, column=0, sticky='w')
            tk.Label(note, text=f'{python_exe()} -m pip install {" ".join(missing)}', font=self.f['mono'],
                     fg=C['muted'], bg=note['bg'], anchor='w').grid(row=1, column=0, sticky='w')
            btn = Button(note, 'Install', lambda m=missing: self._install(m), 'primary', self.f['bold'], height=30)
            btn.grid(row=0, column=1, rowspan=2, padx=(px(12), 0))
            self.rows['_install'] = {'button': btn}
            r += 1
        if not g.steps:
            self._label(body, 'No steps are defined for this game yet.', 'small', 'muted').grid(
                row=r, column=0, columnspan=5, sticky='w')
        for i, st in enumerate(g.steps):
            if i:
                tk.Frame(body, bg=C['line'], height=1).grid(row=r, column=0, columnspan=5, sticky='ew',
                                                            pady=px(14))
                r += 1
            num = tk.Canvas(body, width=px(30), height=px(30), bg=body['bg'], highlightthickness=0, bd=0)
            num.grid(row=r, column=0, rowspan=2, sticky='n', padx=(0, px(14)))
            self._label(body, st.title, 'step').grid(row=r, column=1, sticky='w')
            self._wrap(self._label(body, st.text, 'small', 'muted', anchor='w', justify='left')).grid(
                row=r + 1, column=1, sticky='ew')
            saved = None
            if st.saved or st.choice_sizes:
                text = st.saved_for(self.choices.get(f'{g.key}/{st.id}', set()))
                saved = self._label(body, f'≈ {text}', 'bold', 'ok')
                saved.grid(row=r, column=2, rowspan=2, sticky='e', padx=(px(12), px(12)))
            pill = Pill(body, self.f['small'])
            pill.grid(row=r, column=3, rowspan=2, padx=(0, px(12)))
            actions = tk.Frame(body, bg=body['bg'])
            actions.grid(row=r, column=4, rowspan=2)
            btn = Button(actions, 'Run', lambda s=st: self._run_step(s), 'primary', self.f['bold'], min_width=104)
            btn.pack()
            restore = Button(actions, 'Restore', lambda s=st: self._restore_step(s), 'ghost', self.f['small'],
                             height=26, min_width=104)
            extra = 0
            if st.choice_options:
                self._choice_boxes(body, g, st, saved).grid(row=r + 2, column=1, columnspan=4, sticky='ew',
                                                            pady=(px(8), 0))
                extra = 1
            bar = Bar(body)
            bar.grid(row=r + 2 + extra, column=1, columnspan=4, sticky='ew', pady=(px(10), 0))
            info = self._label(body, '', 'small', 'faint', anchor='w')
            info.grid(row=r + 3 + extra, column=1, columnspan=4, sticky='ew', pady=(px(4), 0))
            bar.grid_remove()
            info.grid_remove()
            self.rows[st.id] = {'num': num, 'pill': pill, 'button': btn, 'bar': bar, 'info': info, 'n': i + 1,
                                'restore': restore}
            self._paint_row(g.key, st.id)
            r += 4 + extra

    def _saved_key(self, g: Game, spec: KeySpec) -> str | None:
        try:
            have = load_keys().get(g.key)
        except (OSError, ValueError):
            return None
        return parse_hex_key(str(have.get(spec.name, '')), spec.size) if isinstance(have, dict) else None

    def _key_check(self, g: Game, spec: KeySpec, value: str) -> bool | None:
        root = find_game_root(self.dirs.get(g.key, ''), g.exe) or ''
        k = (g.key, root, value)
        if k not in self.key_checks:
            self.key_checks[k] = key_opens(root, spec, value) if root else False
        return self.key_checks[k]

    def _key_ok(self, g: Game) -> bool:
        if not self._ready(g):
            return not g.keys
        for spec in g.keys:
            value = self._saved_key(g, spec)
            if value is None or self._key_check(g, spec, value) is False:
                return False
        return True

    def _key_result(self, g: Game, spec: KeySpec, text: str) -> tuple[str, str]:
        value = parse_hex_key(text, spec.size)
        if value is None:
            got = len(''.join(text.split()))
            return f'Enter exactly {spec.size * 2} hex digits (got {got} characters).', 'err'
        if not self._ready(g):
            return 'Choose the game folder first; the key is checked against its .pak files.', 'warn'
        if self._key_check(g, spec, value) is False:
            return "This key does not open the game's .pak files.", 'err'
        try:
            save_key(g.key, spec.name, value)
        except (OSError, ValueError) as e:
            return f'The key could not be saved: {e}', 'err'
        return "Recognized: the key opens the game's .pak files.", 'ok'

    def _key_dialog(self) -> None:
        g = self.games[self.game.get()]
        if self.proc is not None or not g.keys:
            return
        win = tk.Toplevel(self.root, bg=C['card'])
        win.title(f'{g.name} · Key')
        win.transient(self.root)
        win.resizable(False, False)
        body = tk.Frame(win, bg=C['card'])
        body.pack(fill='both', expand=True, padx=px(20), pady=px(18))
        self._label(body, f'{g.name} key', 'step').pack(anchor='w')
        self._label(body, 'The key is not included with this tool. The steps stay disabled until it opens '
                          "the game's .pak files.", 'small', 'muted', justify='left',
                    wraplength=px(520)).pack(anchor='w', pady=(px(6), px(4)))
        checks = []
        for spec in g.keys:
            self._label(body, f'{spec.title} ({spec.size * 2} hex digits)', 'bold').pack(anchor='w', pady=(px(10), px(4)))
            line = tk.Frame(body, bg=C['card'])
            line.pack(fill='x')
            line.columnconfigure(0, weight=1)
            entry = tk.Entry(line, width=66, font=self.f['mono'], bg=C['console'], fg=C['text'],
                             insertbackground=C['text'], relief='flat', highlightthickness=1,
                             highlightbackground=C['line'], highlightcolor=C['accent'])
            entry.grid(row=0, column=0, sticky='ew', ipady=px(5))
            saved = self._saved_key(g, spec)
            if saved:
                entry.insert(0, saved)
            note = self._label(body, '', 'small', 'muted', anchor='w', justify='left', wraplength=px(520))
            note.pack(anchor='w', pady=(px(6), 0))
            if not self._ready(g):
                note.configure(text='Choose the game folder first; the key is checked against its .pak files.',
                               fg=C['warn'])
            elif saved and self._key_check(g, spec, saved) is not False:
                note.configure(text="Recognized: the key opens the game's .pak files.", fg=C['ok'])
            elif saved:
                note.configure(text="This key does not open the game's .pak files.", fg=C['err'])

            def check(spec=spec, entry=entry, note=note) -> None:
                note.configure(text='Checking the key…', fg=C['muted'])
                win.update_idletasks()
                text, fg = self._key_result(g, spec, entry.get())
                note.configure(text=text, fg=C[fg])
                self._refresh()

            Button(line, 'Check key', check, 'primary', self.f['small'], height=30, min_width=104).grid(
                row=0, column=1, padx=(px(10), 0))
            entry.bind('<Return>', lambda _, c=check: c())
            checks.append(entry)
        buttons = tk.Frame(body, bg=C['card'])
        buttons.pack(anchor='e', pady=(px(16), 0))
        Button(buttons, 'Close', win.destroy, 'ghost', self.f['small'], height=30).pack(side='right')
        win.bind('<Escape>', lambda _: win.destroy())
        win.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - win.winfo_width()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - win.winfo_height()) // 3
        win.geometry(f'+{max(x, 0)}+{max(y, 0)}')
        if checks:
            checks[0].focus_set()
        win.grab_set()

    def _choice_boxes(self, parent, g: Game, st: Step, saved: tk.Label | None = None) -> tk.Frame:
        key = f'{g.key}/{st.id}'
        box = tk.Frame(parent, bg=parent['bg'])
        cols = 3
        for c in range(cols):
            box.columnconfigure(c, weight=1, uniform='choice')

        def toggle(value: str, var: tk.BooleanVar) -> None:
            chosen = self.choices.setdefault(key, set())
            if var.get():
                chosen.add(value)
            else:
                chosen.discard(value)
            if saved is not None:
                saved.configure(text=f'≈ {st.saved_for(chosen)}')
            self._save()

        if st.choice_single:
            current = tk.StringVar(value=st.kept(self.choices.get(key, set()))[0])
            box.vars = [current]

            def pick() -> None:
                self.choices[key] = {current.get()}
                if saved is not None:
                    saved.configure(text=f'≈ {st.saved_for(self.choices[key])}')
                self._save()

            for n, (value, label) in enumerate(st.choice_options):
                tk.Radiobutton(box, text=label, variable=current, value=value, command=pick,
                               font=self.f['small'], fg=C['text'], bg=box['bg'], activebackground=box['bg'],
                               activeforeground=C['text'], selectcolor=C['button'], highlightthickness=0, bd=0,
                               anchor='w').grid(row=n // cols, column=n % cols, sticky='w', pady=px(1))
            return box

        fixed = st.fixed()
        box.vars = []
        for n, (value, label) in enumerate(fixed + list(st.choice_options)):
            locked = n < len(fixed)
            var = tk.BooleanVar(value=locked or value in self.choices.get(key, ()))
            box.vars.append(var)
            tk.Checkbutton(box, text=label, variable=var, command=lambda v=value, x=var: toggle(v, x),
                           font=self.f['small'], fg=C['text'], bg=box['bg'], activebackground=box['bg'],
                           activeforeground=C['text'], selectcolor=C['button'], highlightthickness=0, bd=0,
                           disabledforeground=C['faint'], state='disabled' if locked else 'normal',
                           anchor='w').grid(row=n // cols, column=n % cols, sticky='w', pady=px(1))
        return box

    def _paint_row(self, game: str, step: str) -> None:
        row = self.rows.get(step)
        if row is None or game != self.game.get():
            return
        state = self.status[(game, step)]
        num, s = row['num'], px(30)
        num.delete('all')
        if state == 'done':
            draw_shapes(num, s, s, [oval(1, 1, s - 1, s - 1, fill=C['ok_soft'])])
            num.create_text(s / 2, s / 2, text='✓', fill=C['ok'], font=self.f['bold'])
        else:
            color = C['accent'] if state == 'running' else C['line_hover']
            draw_shapes(num, s, s, [oval(1, 1, s - 1, s - 1, outline=color, width=1.5 * SCALE)])
            num.create_text(s / 2, s / 2, text=str(row['n']), fill=C['text'] if state == 'running' else C['muted'],
                            font=self.f['bold'])
        row['pill'].set(*{'idle': ('',), 'running': ('Running', 'running'), 'done': ('Done', 'done'),
                          'failed': ('Failed', 'failed')}[state])
        row['button'].set_text('Run again' if state in ('done', 'failed') else 'Run')
        if state == 'running':
            row['bar'].grid()
            row['info'].grid()
        elif state != 'failed':
            row['bar'].grid_remove()
            row['info'].grid_remove()

    def _update_buttons(self) -> None:
        busy = self.proc is not None
        g = self.games[self.game.get()]
        ok_game = self._ready(g) and not missing_modules(g.requires) and self._key_ok(g)
        restorable = self._restorable(g)
        for st in g.steps:
            row = self.rows.get(st.id)
            if row:
                row['button'].set_enabled(not busy and ok_game and not missing_modules(st.requires))
                if st.id in restorable:
                    row['restore'].pack(pady=(px(4), 0))
                    row['restore'].set_enabled(not busy)
                else:
                    row['restore'].pack_forget()
        self.restore_all_button.set_enabled(not busy and bool(restorable))
        for name, row in self.rows.items():
            if name == '_install' or name.startswith('_key_'):
                row['button'].set_enabled(not busy)
        self.folder_button.set_enabled(not busy)
        self.key_button.set_enabled(not busy)
        self.backup_button.set_enabled(not busy and self.use_backup.get())
        if busy:
            self.stop_button.pack(side='right', padx=(0, px(6)))
        else:
            self.stop_button.pack_forget()

    def _update_backup(self) -> None:
        if not self.use_backup.get():
            text = 'Off: the original files are replaced or deleted.'
        elif self.backup_dir:
            text = (f'Originals are moved to {self.backup_dir}\\<game>-<step>. Press Restore on a step, or '
                    f'Restore all, to put them back.')
        else:
            text = 'Choose a folder on a drive with enough free space for the originals.'
        self.backup_label.configure(text=text)
        self.backup_button.set_enabled(self.proc is None and self.use_backup.get())
        if self.rows:
            self._update_buttons()
        self._save()

    def _select(self, key: str) -> None:
        if key == self.game.get():
            return
        if self.proc is not None:
            self._set_status('Wait until the running step finishes.', 'warn')
            return
        self.game.set(key)

    def _choose_dir(self) -> None:
        g = self.games[self.game.get()]
        d = filedialog.askdirectory(title=f'Select the {g.name} folder', initialdir=self.dirs.get(g.key) or None)
        if not d:
            return
        root = find_game_root(os.path.normpath(d), g.exe)
        if root is None:
            other = next((o for o in self.games.values() if o.key != g.key and find_game_root(d, o.exe)), None)
            hint = (f'This is the {other.name} folder.' if other else
                    f'{g.exe} was not found in this folder or its parents.')
            messagebox.showerror('Game folder', f'{hint}\n\nSelect the folder that contains {g.exe}.')
            return
        self.dirs[g.key] = root
        self._refresh()

    def _choose_backup(self) -> None:
        d = filedialog.askdirectory(title='Select a folder for the original files', initialdir=self.backup_dir or None)
        if d:
            self.backup_dir = os.path.normpath(d)
            self._update_backup()

    def _run_step(self, st: Step) -> None:
        g = self.games[self.game.get()]
        if not self._key_ok(g):
            return
        chosen = self.choices.get(f'{g.key}/{st.id}', set())
        args = [a.replace('{game_dir}', self.dirs[g.key]) for a in st.expand(chosen)] + ['--game', g.key]
        if self.use_backup.get():
            if not self.backup_dir:
                self._choose_backup()
                if not self.backup_dir:
                    return
            target = os.path.join(self.backup_dir, f'{g.key}-{st.id}')
            args += ['--backup', target]
            where = f'The original files are moved to:\n{target}'
        else:
            where = 'No backup: the original files are replaced or deleted and cannot be restored.'
        again = ''
        if st.choice_single:
            label = dict(st.choice_options)[st.kept(chosen)[0]]
            again += f'\n\nSetting: {label}'
        elif st.choice_options:
            kept = st.kept(chosen)
            labels = [label for v, label in st.fixed() + list(st.choice_options) if v in kept or (v, label) in st.fixed()]
            again += f'\n\nKept: {", ".join(labels) if labels else "none of the listed choices"}'
        if st.repeat_warning and self.status[(g.key, st.id)] == 'done':
            again = f'\n\nThis step already ran. {st.repeat_warning}'
        restorable = self._restorable(g)
        later = [s for s in g.steps[g.steps.index(st) + 1:] if s.id in restorable]
        if later:
            names = ', '.join(f'"{s.title}"' for s in later)
            if not messagebox.askyesno(f'{g.name} · {st.title}',
                                       f'{names} already ran after this step and its backup is still there. '
                                       f'Running this step again can undo those steps, and restoring them later '
                                       f'would bring back old files.\n\nRestore {names} first (recommended), or '
                                       f'continue anyway?', icon='warning', default='no'):
                return
        if not messagebox.askyesno(f'{g.name} · {st.title}',
                                   f'{st.text}\n\n{where}{again}\n\nStart the game after this step to check it. '
                                   f'Continue?', icon='warning'):
            return
        self.running = (g.key, st.id)
        self.status[self.running] = 'running'
        self._paint_row(*self.running)
        self.rows[st.id]['bar'].set(0)
        self.rows[st.id]['info'].configure(text='Starting...', fg=C['faint'])
        self._spawn(tool_command(args), st.title, self._step_done)

    def _step_done(self, code: int) -> None:
        key, self.running = self.running, None
        if key is None:
            return
        self.status[key] = 'done' if code == 0 else 'failed'
        self._paint_row(*key)
        row = self.rows.get(key[1])
        if row and code != 0 and key[0] == self.game.get():
            row['info'].configure(text='See the output below for details.', fg=C['err'])
            row['bar'].grid_remove()
        self._refresh_nav()
        if code == 0:
            self._set_status('Done. Start the game and check it before running the next step.', 'ok')
        else:
            self._set_status(f'Failed (exit code {code}).', 'err')
            if not self.console_open:
                self._toggle_console()

    def _backup_of(self, g: Game, st: Step) -> str:
        return os.path.join(self.backup_dir, f'{g.key}-{st.id}') if self.backup_dir else ''

    def _restorable(self, g: Game) -> list[str]:
        return [st.id for st in g.steps if self._backup_of(g, st) and backup_count(self._backup_of(g, st))]

    def _restore_step(self, st: Step) -> None:
        g = self.games[self.game.get()]
        restorable = self._restorable(g)
        later = [s for s in g.steps[g.steps.index(st) + 1:] if s.id in restorable]
        if later:
            messagebox.showinfo(f'{g.name} · Restore',
                                f'Restore "{later[-1].title}" first.\n\nSteps are undone from the last one, '
                                f'because a later step started from the files the earlier step made. '
                                f'Use "Restore all" to undo every step in the right order.')
            return
        path = self._backup_of(g, st)
        if not messagebox.askyesno(f'{g.name} · Restore {st.title}',
                                   f'Put back the files that "{st.title}" changed, from:\n{path}\n\n'
                                   f'Close the game first. Continue?', icon='warning'):
            return
        self._run_restores(g, [st])

    def _restore_all(self) -> None:
        g = self.games[self.game.get()]
        restorable = self._restorable(g)
        steps = [st for st in reversed(g.steps) if st.id in restorable]
        if not steps:
            return
        names = ', '.join(f'"{st.title}"' for st in steps)
        if not messagebox.askyesno(f'{g.name} · Restore all',
                                   f'Undo {names} in this order and put the original files back from:\n'
                                   f'{self.backup_dir}\n\nClose the game first. Continue?', icon='warning'):
            return
        self._run_restores(g, steps)

    def _run_restores(self, g: Game, steps: list[Step]) -> None:
        queue_ = list(steps)

        def next_step(code: int = 0) -> None:
            if code != 0:
                self._set_status(f'Restore failed (exit code {code}).', 'err')
                if not self.console_open:
                    self._toggle_console()
                self._refresh_nav()
                return
            if not queue_:
                self._set_status('Restored. The changed files are back to how they were before those steps.', 'ok')
                self._refresh_nav()
                self._update_buttons()
                return
            st = queue_.pop(0)

            def done(c: int, st=st) -> None:
                if c == 0:
                    self.status[(g.key, st.id)] = 'idle'
                    self._paint_row(g.key, st.id)
                next_step(c)

            self._spawn(tool_command(['restore', '--backup', self._backup_of(g, st)]), f'Restoring {st.title}', done)

        next_step()

    def _install(self, names: list[str]) -> None:
        def done(code: int) -> None:
            importlib.invalidate_caches()
            self._build_steps()
            self._set_status('Installed.' if code == 0 else 'Install failed.', 'ok' if code == 0 else 'err')

        self._spawn([python_exe(), '-m', 'pip', 'install', *names], 'Installing ' + ', '.join(names), done)

    def _spawn(self, cmd: list[str], label: str, on_done) -> None:
        if self.proc is not None:
            return
        shown = ' '.join(f'"{a}"' if ' ' in a or '(' in a else a for a in cmd[1:] if a not in ('-u', TOOL_FLAG))
        self._write(f'\n$ {"gow-shrink" if FROZEN else "python"} {shown}\n')
        env = dict(os.environ, PYTHONIOENCODING='utf-8')
        flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
        try:
            self.proc = subprocess.Popen(cmd, cwd=ROOT_DIR, env=env, stdout=subprocess.PIPE,
                                         stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=flags)
        except OSError as e:
            self._write(f'failed to start: {e}\n')
            on_done(1)
            return
        self.on_done = on_done
        self._set_status(f'{label}...', 'accent')
        self._update_buttons()
        threading.Thread(target=self._reader, args=(self.proc,), daemon=True).start()

    def _reader(self, proc: subprocess.Popen) -> None:
        decoder = codecs.getincrementaldecoder('utf-8')(errors='replace')
        pending = ''
        while True:
            chunk = proc.stdout.read1(4096)
            text = pending + decoder.decode(chunk, final=not chunk)
            pending = ''
            if chunk and text.endswith('\r'):
                text, pending = text[:-1], '\r'
            if text:
                self.out_queue.put(text)
            if not chunk:
                break
        self.out_queue.put((proc.wait(),))

    def _poll(self) -> None:
        try:
            while True:
                item = self.out_queue.get_nowait()
                if isinstance(item, tuple):
                    self._finished(item[0])
                else:
                    self._write(item)
                    self._progress(item)
        except queue.Empty:
            pass
        self.root.after(50, self._poll)

    def _progress(self, text: str) -> None:
        if not self.running or self.running[0] != self.game.get():
            return
        row = self.rows.get(self.running[1])
        lines = [ln.strip() for ln in re.split(r'[\r\n]', text) if ln.strip()]
        if not row or not lines:
            return
        m = re.search(r'(\d{1,3}(?:\.\d+)?)%', lines[-1])
        if m:
            row['bar'].set(float(m.group(1)) / 100)
        row['info'].configure(text=lines[-1][:140], fg=C['faint'])

    def _finished(self, code: int) -> None:
        self.proc = None
        self._write(f'[exit code {code}]\n')
        done, self.on_done = self.on_done, None
        if done:
            done(code)
        self._update_buttons()

    def _set_status(self, text: str, color: str = 'muted') -> None:
        self.status_label.configure(text=text, fg=C[color])

    def _toggle_console(self) -> None:
        self.console_open = not self.console_open
        if self.console_open:
            self.console.grid()
        else:
            self.console.grid_remove()
        self.console_button.set_text('Hide output' if self.console_open else 'Show output')

    def _write(self, text: str) -> None:
        self.log.configure(state='normal')
        first = int(self.log.index('end-1c').split('.')[0])
        for i, part in enumerate(text.replace('\r\n', '\n').split('\r')):
            if i:
                self.log.delete('end-1c linestart', 'end-1c')
            self.log.insert('end', part)
        last = int(self.log.index('end-1c').split('.')[0])
        for n in range(first, last + 1):
            start, end = f'{n}.0', f'{n}.end'
            line = self.log.get(start, end)
            for tag in ('cmd', 'ok', 'fail', 'dim'):
                self.log.tag_remove(tag, start, end)
            tag = ('cmd' if line.startswith('$ ') else
                   'fail' if ('[FAIL]' in line or 'Error' in line or 'error:' in line
                              or (line.startswith('[exit code') and line != '[exit code 0]')) else
                   'ok' if '[OK]' in line or '[RESTORED]' in line or line == '[exit code 0]' else
                   'dim' if line.startswith('[SKIP]') else None)
            if tag:
                self.log.tag_add(tag, start, end)
        self.log.see('end')
        self.log.configure(state='disabled')

    def _stop(self) -> None:
        if self.proc and messagebox.askyesno(
                'Stop', 'Stop the running step? A file that is being written may be left unfinished.',
                icon='warning'):
            self.proc.terminate()

    def _save(self) -> None:
        save_settings({'game': self.game.get(), 'dirs': self.dirs, 'backup': self.use_backup.get(),
                       'backup_dir': self.backup_dir, 'choices': {k: sorted(v) for k, v in self.choices.items()}})

    def _close(self) -> None:
        if self.proc is not None:
            if not messagebox.askyesno('Quit', 'A step is still running. Stop it and quit?', icon='warning'):
                return
            self.proc.terminate()
        self._save()
        self.root.destroy()


def setup_window(root: tk.Tk) -> None:
    global SCALE
    SCALE = max(1.0, root.winfo_fpixels('1i') / 96)
    root.title('Game Optimization Wizard')
    root.geometry(f'{px(1040)}x{px(820)}')
    root.minsize(px(900), px(480))
    if os.name == 'nt':
        try:
            import ctypes
            root.update()
            hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
            value = ctypes.c_int(1)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(value), ctypes.sizeof(value))
        except (AttributeError, OSError):
            pass


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == TOOL_FLAG:
        return run_tool(sys.argv[2:])
    if os.name == 'nt':
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass
    root = tk.Tk()
    games = load_games()
    if not games:
        root.withdraw()
        messagebox.showerror('gow-shrink', f'No games with an "app" section in {GAMES_FILE}.')
        return 1
    setup_window(root)
    App(root, games)
    root.mainloop()
    return 0


if __name__ == '__main__':
    multiprocessing.freeze_support()
    sys.exit(main())
