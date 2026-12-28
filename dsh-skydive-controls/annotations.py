"""On-screen replies, drawings, labels and captions. Replies and captions appear in the panel under the bar (``bubble.py``).

``NoteModel`` is pure data so grouping, expiry and hit areas are testable without a GUI.
``NoteOverlay`` paints it in click-through windows that are excluded from screenshots, so a
drawing never covers what the model has to see and never blocks the user's mouse.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass, field, replace
import itertools
import os
from queue import Empty, SimpleQueue
import re
import threading
import time

from bubble import Bubble
from cursor_overlay import CHROMA, _make_click_through, _virtual_bounds, toplevel_handle, transparent_layer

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
PANEL = ('caption', 'reply')  # one of these at a time, under the bar
TEXT, GROUND = '#14181f', '#ffffff'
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
    text_color: str = TEXT
    bg_color: str = GROUND

    def add(self, note):
        if note.kind in PANEL:
            self.items = [item for item in self.items if item.kind not in PANEL]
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
        """Bounding box of each drawing group; labels and the panel get theirs when painted."""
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


def rounded(box, radius):
    """Points of a smooth polygon that looks like a box with round corners."""
    left, top, right, bottom = box
    r = min(radius, (right - left) / 2, (bottom - top) / 2)
    points = []
    for x, y, dx, dy in ((left, top, 0, r), (left, top, r, 0), (right, top, -r, 0), (right, top, 0, r),
                         (right, bottom, 0, -r), (right, bottom, -r, 0), (left, bottom, r, 0), (left, bottom, 0, -r)):
        points.append((x + dx, y + dy))
    path = []
    for i, corner in ((0, (left, top)), (2, (right, top)), (4, (right, bottom)), (6, (left, bottom))):
        # A repeated point keeps the straight sides straight; the corner itself is the control point of the curve.
        path += [points[i], points[i], corner, points[i + 1], points[i + 1]]
    return [value for point in path for value in point]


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
    room = 0

    def begin(self): pass
    def doing(self, text): pass
    def show(self, cmd, point): return True
    def say(self, text): pass
    def style(self, text=None, bg=None): return True
    def clear(self): pass
    def suspend(self, timeout=0.0): return True
    def resume(self): pass


EXCLUDE_FROM_CAPTURE = 0x11


def exclude_from_capture(hwnd):
    """Windows 10 2004+: visible to the user, absent from every screenshot and recording."""
    if os.environ.get('DSH_SKYDIVE_CAPTURABLE') == '1':  # only for documentation screenshots
        return False
    call = ctypes.windll.user32.SetWindowDisplayAffinity
    call.argtypes = (wintypes.HWND, wintypes.DWORD)
    call.restype = wintypes.BOOL
    return bool(call(hwnd, EXCLUDE_FROM_CAPTURE))


class NoteOverlay:
    """Thread-safe producer facade. All Tk work happens in ``_pump`` on the Tk thread."""

    def __init__(self, root, *, text_color=TEXT, bg_color=GROUND, on_style=None,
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
        self._cross_group = self._cross_box = None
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
        self._doing = ''
        self.bubble = Bubble(root, self.scale, self._protect)
        root.bind('<Configure>', lambda event: self._follow() if event.widget is root else None, add='+')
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

    def doing(self, text):
        """What happens right now, in a few words; '' when nothing does. A reply on the screen goes first."""
        self._events.put(('doing', str(text)[:80]))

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

    @property
    def room(self):
        return 0 if self._closed or self._suspended else self.bubble.room

    # -- Tk thread only --------------------------------------------------------------------
    def _protect(self, hwnd):
        if not exclude_from_capture(hwnd):
            self.excluded = False

    def _follow(self):
        if not (self._closed or self._suspended):
            self.bubble.follow()

    def _panel(self):
        """Bring the panel under the bar up to date. True while it moves."""
        model, bubble = self.model, self.bubble
        note = next((item for item in reversed(model.items) if item.kind in PANEL), None)
        if note is not None:
            bubble.show(note.text, note.color or model.text_color, model.bg_color, alive=bool(self._doing))
        else:
            bubble.show(self._doing, model.text_color, model.bg_color, step=True)
        moving = bubble.step(self._clock())
        self._painted.pop(REPLY_ID, None), self._painted.pop(CAPTION_ID, None)
        if note is not None and bubble.box:
            left, top, right, bottom = bubble.box
            self._painted[note.group] = left, top + 12, right, bottom  # not when the pointer is still on the bar
        return moving

    def _window(self, name, alpha):
        """Create a full-desktop transparent layer without taking the user's focus."""
        entry = self._windows.get(name)
        if entry:
            return entry
        user32 = ctypes.windll.user32
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.SetForegroundWindow.argtypes = (wintypes.HWND,)
        before = user32.GetForegroundWindow()
        window, canvas, hwnd = transparent_layer(self._root, self.origin, self.size, alpha)
        if hwnd is None:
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
        self.bubble.hide()
        self._show_cross(None)

    def _apply(self, event):
        tag = event[0]
        if tag == 'add':
            self.model.add(event[1])
        elif tag == 'clear':
            self.model.clear()
        elif tag == 'doing':
            self._doing = event[1]
            return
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
                moving = self._panel()
                if self.model.items:
                    self._hover()
                else:
                    self._show_cross(None)
            else:
                moving = False
            self._root.after(min(16, self._frame_ms) if moving else self._frame_ms, self._pump)
        except (self._tk.TclError, OSError) as exc:
            self.failure = exc
            self._closed = True

    def _paint(self):
        model = self.model
        self._painted = dict(model.boxes())
        ink = [item for item in model.items if item.kind != 'marker' and item.kind not in PANEL]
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
        x, y = item.points[0]
        text = canvas.create_text(x - ox, y - oy, text=item.text, fill=item.color or self.model.text_color, anchor='nw',
                                  font=('Microsoft YaHei UI', 11), width=min(420 * self.scale, screen_w * 0.5))
        box = canvas.bbox(text)
        # Keep a label that starts near an edge fully on screen.
        dx, dy = min(0, screen_w - ox - 14 - box[2]), min(0, screen_h - oy - 14 - box[3])
        canvas.move(text, dx, dy)
        pad = 11 * self.scale
        box = (box[0] + dx - pad, box[1] + dy - pad * .7, box[2] + dx + pad, box[3] + dy + pad * .7)
        if item.bg:
            panel = canvas.create_polygon(*rounded(box, 10 * self.scale), smooth=True, fill=self.model.bg_color)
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
        if group in (REPLY_ID, CAPTION_ID):  # still being read
            self.model.items = [replace(item, expires=max(item.expires, self._clock() + 2))
                                if item.kind in PANEL and item.expires
                                else item for item in self.model.items]
        self._show_cross(group)

    def _show_cross(self, group):
        box = self._painted.get(group)
        if (group, box) == (self._cross_group, self._cross_box):
            return
        self._cross_group, self._cross_box = group, box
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
            label = tk.Label(window, text='✕', bg='#3a4252', fg='white', font=('Segoe UI Symbol', 9), cursor='hand2')
            label.pack(fill='both', expand=True)
            label.bind('<ButtonRelease-1>', lambda _: self._dismiss())
            window.update_idletasks()
            hwnd, gdi, user = toplevel_handle(window), ctypes.windll.gdi32, ctypes.windll.user32
            gdi.CreateEllipticRgn.restype = wintypes.HANDLE
            user.SetWindowRgn.argtypes = (wintypes.HWND, wintypes.HANDLE, wintypes.BOOL)
            user.SetWindowRgn(hwnd, gdi.CreateEllipticRgn(0, 0, side + 1, side + 1), True)
            exclude_from_capture(hwnd)
            self._cross = {'window': window, 'side': side, 'at': (0, 0)}
        left = max(self.origin[0], round(box[0] - side * .6))
        top = max(self.origin[1], round(box[1] - side * .6))
        if group in (REPLY_ID, CAPTION_ID):  # at the right end, clear of the bar above it
            left, top = round(box[2] - side * .7), round(box[1] - 12)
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
