"""On-screen replies, drawings, labels and captions.

``NoteModel`` is pure data so grouping, expiry and hit areas are testable without a GUI.
``NoteOverlay`` paints it in click-through windows that are excluded from screenshots, so a
drawing never covers what the model has to see and never blocks the user's mouse.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import itertools
from queue import Empty, SimpleQueue
import re
import threading
import time

from cursor_overlay import CHROMA, _make_click_through, _virtual_bounds

COLORS = {
    'coral': '#ff6f61', 'amber': '#ffb020', 'sky': '#4db5ff', 'mint': '#3fd9a4', 'violet': '#9a7bff',
    'white': '#ffffff', 'ink': '#1b2333', 'red': '#ff3b30', 'crimson': '#dc143c', 'maroon': '#800000',
    'yellow': '#ffd60a', 'blue': '#2f7bff', 'green': '#34c759', 'lime': '#a6e22e', 'purple': '#af52de',
    'pink': '#ff7eb6', 'magenta': '#ff2dba', 'orange': '#ff9500', 'peach': '#ffb59a', 'gold': '#e6b422',
    'emerald': '#2ecc71', 'rose': '#ff4f7b', 'cyan': '#32d3e6', 'teal': '#1fa89c', 'indigo': '#5856d6',
    'navy': '#1f3a68', 'brown': '#8b5a2b', 'chocolate': '#7b3f00', 'tan': '#d2b48c', 'beige': '#f5f0dc',
    'cream': '#fff6dc', 'gray': '#8e8e93', 'grey': '#8e8e93', 'silver': '#c7c7cc', 'black': '#000000',
}
MAX_ITEMS = 240
REPLY_ID = 'reply'
CAPTION_ID = 'caption'


def color(value, default):
    """Resolve a colour name or #RRGGBB; anything else becomes the default."""
    text = str(value or '').strip().lower()
    text = COLORS.get(text, text)
    if not re.fullmatch(r'#[0-9a-f]{6}', text):
        return default
    return '#010204' if text == CHROMA else text  # the exact chroma key would be invisible


@dataclass(frozen=True)
class Note:
    kind: str                 # pen | marker | label | caption | reply
    group: str
    points: tuple = ()
    text: str = ''
    color: str = '#ff6f61'
    width: float = 5.0
    bg: bool = True
    expires: float | None = None


@dataclass
class NoteModel:
    items: list = field(default_factory=list)
    text_color: str = '#ffffff'
    bg_color: str = '#1d2b44'

    def add(self, note):
        if note.kind in ('caption', 'reply'):
            # One live subtitle and one reply at a time.
            self.items = [item for item in self.items if item.kind != note.kind]
        self.items.append(note)
        del self.items[:-MAX_ITEMS]

    def clear(self, group=None):
        kept = [] if group is None else [item for item in self.items if item.group != group]
        removed = len(kept) != len(self.items)
        self.items = kept
        return removed

    def expire(self, at):
        kept = [item for item in self.items if item.expires is None or item.expires > at]
        removed = len(kept) != len(self.items)
        self.items = kept
        return removed

    def boxes(self):
        """Bounding box of each drawing group; replies and captions have their own box when painted."""
        result = {}
        for item in self.items:
            if not item.points:
                continue
            xs = [x for x, _ in item.points]
            ys = [y for _, y in item.points]
            pad = item.width / 2 + 4
            box = (min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad)
            old = result.get(item.group)
            result[item.group] = box if old is None else (
                min(old[0], box[0]), min(old[1], box[1]), max(old[2], box[2]), max(old[3], box[3]))
        return result


def hovered(boxes, x, y, margin=18):
    """The smallest box under the pointer wins, so a small note inside a large one stays reachable."""
    inside = [(name, b) for name, b in boxes.items()
              if b[0] - margin <= x <= b[2] + margin and b[1] - margin <= y <= b[3] + margin]
    return min(inside, key=lambda item: (item[1][2] - item[1][0]) * (item[1][3] - item[1][1]))[0] if inside else None


def reply_ttl(text):
    return min(45.0, max(8.0, 5.0 + len(text) * 0.12))


def note_from(cmd, group, point, at, text_color, scale=1.0):
    """Translate one parsed overlay command into a Note in physical screen pixels."""
    verb, args = cmd.verb.lower(), cmd.args
    ttl = args.get('ttl')
    expires = at + float(ttl) / 1000 if ttl else None
    if verb in ('pen', 'marker'):
        points = tuple(point(x, y) for x, y in args['points'])
        width = float(args.get('width') or (18 if verb == 'marker' else 5)) * scale
        return Note(verb, group, points, color=color(args.get('color'), '#ffd60a' if verb == 'marker' else '#ff6f61'),
                    width=max(1.0, min(80.0, width)), expires=expires)
    text = str(args.get('text') or '').strip()[:1200]
    if not text:
        raise ValueError('Empty text')
    if verb == 'label':
        return Note('label', group, (point(args['x'], args['y']),), text, color(args.get('color'), text_color),
                    bg=args.get('bg', True) is not False, expires=expires)
    if verb == 'caption':
        return Note('caption', CAPTION_ID, text=text, color=text_color, expires=expires or at + 7)
    return Note('reply', REPLY_ID, text=text, color=text_color, expires=at + reply_ttl(text))


class NullNotes:
    """No-op used in tests and if this desktop cannot host the overlay."""

    failure = None

    def begin(self): pass
    def show(self, cmd, point): return True
    def say(self, text): pass
    def style(self, text=None, bg=None): return True
    def clear(self): pass
    def suspend(self, timeout=0.0): return True
    def resume(self): pass


EXCLUDE_FROM_CAPTURE = 0x11


def exclude_from_capture(hwnd):
    """Windows 10 2004+: visible to the user, absent from every screenshot and recording."""
    import ctypes
    from ctypes import wintypes
    import os
    if os.environ.get('DSH_SKYDIVE_CAPTURABLE') == '1':  # only for documentation screenshots
        return False
    call = ctypes.windll.user32.SetWindowDisplayAffinity
    call.argtypes = (wintypes.HWND, wintypes.DWORD)
    call.restype = wintypes.BOOL
    return bool(call(hwnd, EXCLUDE_FROM_CAPTURE))


def toplevel_handle(window):
    import ctypes
    from ctypes import wintypes
    get = ctypes.windll.user32.GetAncestor
    get.argtypes = (wintypes.HWND, wintypes.UINT)
    get.restype = wintypes.HWND
    child = int(window.winfo_id())
    return int(get(child, 2) or child)


class NoteOverlay:
    """Thread-safe producer facade. All Tk work happens in ``_pump`` on the Tk thread."""

    def __init__(self, root, *, text_color='#ffffff', bg_color='#1d2b44', on_style=None,
                 clock=time.monotonic, frame_ms=40):
        import tkinter as tk
        self._tk, self._root, self._clock, self._frame_ms = tk, root, clock, frame_ms
        self._events = SimpleQueue()
        self._owner = threading.get_ident()
        self._groups = itertools.count(1)
        self._group = 'notes-0'
        self._on_style = on_style
        self._suspended = self._closed = False
        self._windows = {}
        self._dirty = False
        self._cross = None
        self._cross_group = None
        self._painted = {}
        self.excluded = True
        self.failure = None
        self.model = NoteModel(text_color=text_color, bg_color=bg_color)
        bounds = _virtual_bounds(root)
        self.origin, self.size = bounds[:2], bounds[2:]
        try:
            self.scale = max(1.0, root.winfo_fpixels('1i') / 96.0)
        except Exception:
            self.scale = 1.0
        root.after(frame_ms, self._pump)

    # -- producers (any thread) ----------------------------------------------------------
    def begin(self):
        """Start a new group; one X removes one task's drawing."""
        self._group = f'notes-{next(self._groups)}'

    def show(self, cmd, point):
        if self._closed:
            return False
        self._events.put(('add', note_from(cmd, self._group, point, self._clock(), None, self.scale)))
        return True

    def say(self, text):
        text = str(text).strip()[:1200]
        if text:
            self._events.put(('add', Note('reply', REPLY_ID, text=text, color=None,
                                          expires=self._clock() + reply_ttl(text))))

    def style(self, text=None, bg=None):
        new_text, new_bg = color(text, None), color(bg, None)
        if new_text is None and new_bg is None:
            return False
        self._events.put(('style', new_text, new_bg))
        return True

    def clear(self):
        self._events.put(('clear',))

    def suspend(self, timeout=1.5):
        """Hide before a screenshot, only when Windows could not exclude the overlay from capture."""
        if self._closed or self.excluded:
            return True
        if threading.get_ident() == self._owner:
            self._suspended = True
            self._hide()
            return True
        done = threading.Event()
        self._events.put(('suspend', done))
        return done.wait(timeout)

    def resume(self):
        if not self.excluded:
            self._events.put(('resume',))

    # -- Tk thread only --------------------------------------------------------------------
    def _window(self, name, alpha):
        """Create a full-desktop transparent layer without taking the user's focus."""
        entry = self._windows.get(name)
        if entry:
            return entry
        import ctypes
        from ctypes import wintypes
        tk, user32 = self._tk, ctypes.windll.user32
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.SetForegroundWindow.argtypes = (wintypes.HWND,)
        before = user32.GetForegroundWindow()
        window = tk.Toplevel(self._root)
        window.withdraw()
        window.overrideredirect(True)
        window.configure(bg=CHROMA)
        window.attributes('-topmost', True)
        window.attributes('-transparentcolor', CHROMA)
        if alpha < 1:
            window.attributes('-alpha', alpha)
        width, height = self.size
        window.geometry(f'{width}x{height}+{self.origin[0]}+{self.origin[1]}')
        canvas = tk.Canvas(window, width=width, height=height, bg=CHROMA, highlightthickness=0, bd=0, takefocus=0)
        canvas.pack(fill='both', expand=True)
        window.update_idletasks()
        hwnd = toplevel_handle(window)
        if not _make_click_through(int(window.winfo_id())) or not _make_click_through(hwnd):
            window.destroy()
            raise OSError('transparent annotation window is unavailable')
        if not exclude_from_capture(hwnd):
            self.excluded = False
        if before and user32.GetForegroundWindow() == hwnd and before != hwnd:
            user32.SetForegroundWindow(before)
        entry = self._windows[name] = {'window': window, 'canvas': canvas, 'hwnd': hwnd, 'shown': False}
        return entry

    def _set_shown(self, entry, shown):
        if shown and not entry['shown']:
            entry['window'].deiconify()
            _make_click_through(entry['hwnd'])
            exclude_from_capture(entry['hwnd'])
        elif not shown and entry['shown']:
            entry['window'].withdraw()
        entry['shown'] = shown

    def _hide(self):
        for entry in self._windows.values():
            self._set_shown(entry, False)
        self._show_cross(None)

    def _apply(self, event):
        tag = event[0]
        if tag == 'add':
            self.model.add(event[1])
        elif tag == 'clear':
            self.model.clear()
        elif tag == 'style':
            self.model.text_color = event[1] or self.model.text_color
            self.model.bg_color = event[2] or self.model.bg_color
            if self._on_style:
                self._on_style(self.model.text_color, self.model.bg_color)
        elif tag == 'suspend':
            self._suspended = True
            self._hide()
            event[1].set()
            return
        elif tag == 'resume':
            self._suspended = False
        self._dirty = True

    def _pump(self):
        if self._closed:
            return
        try:
            while True:
                try:
                    self._apply(self._events.get_nowait())
                except Empty:
                    break
            self._dirty |= self.model.expire(self._clock())
            if not self._suspended:
                if self._dirty:
                    self._paint()
                    self._dirty = False
                if self.model.items:
                    self._hover()
                else:
                    self._show_cross(None)
            self._root.after(self._frame_ms, self._pump)
        except (self._tk.TclError, OSError) as exc:
            self.failure = exc
            self._closed = True

    def _paint(self):
        model = self.model
        self._painted = dict(model.boxes())
        ink = [item for item in model.items if item.kind != 'marker']
        wash = [item for item in model.items if item.kind == 'marker']
        for name, items, alpha in (('marker', wash, 0.42), ('ink', ink, 1.0)):
            if not items:
                if name in self._windows:
                    self._windows[name]['canvas'].delete('all')
                    self._set_shown(self._windows[name], False)
                continue
            entry = self._window(name, alpha)
            entry['canvas'].delete('all')
            for item in items:
                self._draw(entry['canvas'], item)
            self._set_shown(entry, True)

    def _draw(self, canvas, item):
        ox, oy = self.origin
        if item.kind in ('pen', 'marker'):
            coords = [value for x, y in item.points for value in (x - ox, y - oy)]
            canvas.create_line(*coords, fill=item.color, width=item.width, capstyle='round', joinstyle='round',
                               smooth=len(item.points) > 2)
            return
        screen_w, screen_h = self._root.winfo_screenwidth(), self._root.winfo_screenheight()
        size = 12 if item.kind == 'caption' else 11
        tint = item.color or self.model.text_color
        font = ('Microsoft YaHei UI', size)
        if item.kind == 'label':
            x, y = item.points[0]
            text = canvas.create_text(x - ox, y - oy, text=item.text, fill=tint, font=font, anchor='nw',
                                      width=min(420 * self.scale, screen_w * 0.5))
        elif item.kind == 'caption':
            text = canvas.create_text(screen_w / 2 - ox, screen_h - 190 * self.scale - oy, text=item.text, fill=tint,
                                      font=font, anchor='s', justify='center', width=screen_w * 0.6)
        else:
            text = canvas.create_text(screen_w - 36 * self.scale - ox, 60 * self.scale - oy, text=item.text, fill=tint,
                                      font=font, anchor='ne', width=min(460 * self.scale, screen_w * 0.45))
        box = canvas.bbox(text)
        # Keep a label that starts near an edge fully on screen.
        dx = min(0, screen_w - ox - 14 - box[2]) if item.kind == 'label' else 0
        dy = min(0, screen_h - oy - 14 - box[3]) if item.kind == 'label' else 0
        canvas.move(text, dx, dy)
        pad = 11 * self.scale
        box = (box[0] + dx - pad, box[1] + dy - pad * .7, box[2] + dx + pad, box[3] + dy + pad * .7)
        if item.bg:
            panel = canvas.create_rectangle(*box, fill=self.model.bg_color, outline='#5d7599', width=1)
            canvas.tag_lower(panel, text)
        area = (box[0] + ox, box[1] + oy, box[2] + ox, box[3] + oy)
        old = self._painted.get(item.group)
        self._painted[item.group] = area if old is None else (
            min(old[0], area[0]), min(old[1], area[1]), max(old[2], area[2]), max(old[3], area[3]))

    def _hover(self):
        x, y = self._root.winfo_pointerxy()
        group = hovered(self._painted, x, y)
        if group is None and self._cross_group and self._cross and self._cross_group in self._painted:
            left, top = self._cross['at']
            side = self._cross['side']
            if left - 6 <= x <= left + side + 6 and top - 6 <= y <= top + side + 6:
                group = self._cross_group  # reaching for the button must not hide it
        self._show_cross(group)

    def _show_cross(self, group):
        if group == self._cross_group:
            return
        self._cross_group = group
        if group is None:
            if self._cross:
                self._cross['window'].withdraw()
            return
        side = round(24 * self.scale)
        if self._cross is None:
            tk = self._tk
            window = tk.Toplevel(self._root)
            window.withdraw()
            window.overrideredirect(True)
            window.attributes('-topmost', True)
            label = tk.Label(window, text='✕', bg='#b3344b', fg='white', font=('Segoe UI Symbol', 10), cursor='hand2')
            label.pack(fill='both', expand=True)
            label.bind('<ButtonRelease-1>', lambda _: self._dismiss())
            window.update_idletasks()
            exclude_from_capture(toplevel_handle(window))
            self._cross = {'window': window, 'side': side, 'at': (0, 0)}
        box = self._painted[group]
        left = max(self.origin[0], round(box[0] - side * .6))
        top = max(self.origin[1], round(box[1] - side * .6))
        self._cross['at'] = (left, top)
        window = self._cross['window']
        window.geometry(f'{side}x{side}+{left}+{top}')
        window.deiconify()
        window.lift()

    def _dismiss(self):
        group = self._cross_group
        self._show_cross(None)
        if group and self.model.clear(group):
            self._dirty = True
