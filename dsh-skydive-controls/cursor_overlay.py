"""Blue agent-pointer overlay for background mouse actions.

The real mouse is never moved. Voice worker threads submit timestamped pointer
intents; only the Tk thread paints them in a transparent, click-through window.
The model at the top is pure geometry so its timing can be tested without a GUI.
"""
from __future__ import annotations

from bisect import bisect_right
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import math
from queue import Empty, SimpleQueue
import threading
import time

from layered import Sprite, pointer_picture, ring_picture

POINTER_SIZE, RING_SIZE = .7, .8  # the user wants them small


# The pointer itself is drawn by layered.py: unmistakably blue, with a white edge for dark targets.
TRAIL_BRIGHT = '#5ab8ff'
TRAIL_DIM = '#1d5ec7'
RING_BRIGHT = '#4aa8ff'
RING_DIM = '#1a6fe6'

# Chroma key for Tk's fully transparent pixels. None of the drawing colours use it.
CHROMA = '#010203'
FRAME_MS = 16
TRAIL_LINGER = 0.22
PRESS_S = 0.16  # the pointer shrinks for a moment when it clicks
PRESS_STEPS = 4
RINGS = 3  # click rings on the screen at the same time


def _mix(first, second, amount):
    amount = min(1.0, max(0.0, amount))
    a = tuple(int(first[i:i + 2], 16) for i in (1, 3, 5))
    b = tuple(int(second[i:i + 2], 16) for i in (1, 3, 5))
    return '#%02x%02x%02x' % tuple(round(x + (y - x) * amount) for x, y in zip(a, b))


@dataclass(frozen=True)
class HitPulse:
    x: float
    y: float
    radius: float
    width: float
    color: str
    kind: str
    progress: float


@dataclass(frozen=True)
class CursorFrame:
    visible: bool = False
    x: float = 0.0
    y: float = 0.0
    trail: tuple[tuple[float, float], ...] = ()
    trail_width: float = 0.0
    trail_color: str = TRAIL_BRIGHT
    pulses: tuple[HitPulse, ...] = ()
    press: float = 0.0


HIDDEN = CursorFrame()


class CursorModel:
    """Deterministic pointer trajectory, click ripples and drag trail.

    Times are monotonic seconds. A new target starts from wherever an in-flight
    glide has reached, so the pointer never jumps backwards to an old target.
    """

    def __init__(self):
        self.visible = False
        self._track = None
        self._pulses = []

    def begin(self, at):
        self.visible = False
        self._track = None
        self._pulses.clear()

    def end(self, at):
        self.begin(at)

    def position(self, at):
        track = self._track
        if track is None:
            return None
        if track['kind'] == 'glide':
            start = track['start']
            duration = track['duration']
            x0, y0 = track['from']
            x1, y1 = track['to']
            if duration <= 0 or at >= start + duration:
                return x1, y1
            if at <= start:
                return x0, y0
            u = (at - start) / duration
            eased = 1 - (1 - u) ** 3
            return x0 + (x1 - x0) * eased, y0 + (y1 - y0) * eased
        times, points = track['times'], track['points']
        if at <= times[0]:
            return points[0]
        if at >= times[-1]:
            return points[-1]
        index = bisect_right(times, at) - 1
        t0, t1 = times[index], times[index + 1]
        x0, y0 = points[index]
        x1, y1 = points[index + 1]
        u = (at - t0) / (t1 - t0) if t1 > t0 else 1.0
        return x0 + (x1 - x0) * u, y0 + (y1 - y0) * u

    @staticmethod
    def _glide_duration(distance):
        if distance < 0.5:
            return 0.0
        return min(0.08, max(0.04, distance / 5000.0))  # a click does not wait for this; slower, and it lags behind

    def move_to(self, x, y, at, *, duration=None):
        """Glide to a screen point; the first point of a task appears in place."""
        x, y = float(x), float(y)
        current = self.position(at) if self.visible else None
        self.visible = True
        if current is None:
            self._track = {'kind': 'glide', 'from': (x, y), 'to': (x, y), 'start': at, 'duration': 0.0}
            return at
        distance = math.hypot(x - current[0], y - current[1])
        if duration is None:
            duration = self._glide_duration(distance)
        self._track = {'kind': 'glide', 'from': current, 'to': (x, y), 'start': at, 'duration': max(0.0, duration)}
        return at + max(0.0, duration)

    def _add_pulse(self, x, y, start, kind):
        if kind == 'double_click':
            # Two quick rings, like a real double click.
            for offset, duration in ((0.0, 0.40), (0.105, 0.40)):
                self._pulses.append({'x': float(x), 'y': float(y), 'start': start + offset,
                                     'duration': duration, 'kind': 'click', 'width': 3.2,
                                     'r0': 7.0, 'r1': 30.0})
            return
        duration = 0.46 if kind.startswith('scroll_') else 0.42 if kind == 'right_click' else 0.38
        width = 3.4 if kind == 'right_click' else 3.0
        self._pulses.append({'x': float(x), 'y': float(y), 'start': start, 'duration': duration,
                             'kind': kind, 'width': width, 'r0': 7.0, 'r1': 31.0})

    def hit(self, x, y, at, kind='click'):
        """Move to a target and ripple when the visual pointer reaches it."""
        arrival = self.move_to(x, y, at)
        self._add_pulse(x, y, arrival, kind)
        return arrival

    def follow(self, points, at, *, lead=0.015, interval=0.01):
        """Trace a drag/stroke path with the same sample timing as background input."""
        points = [(float(x), float(y)) for x, y in points]
        if not points:
            return at
        times = [at]
        for index in range(1, len(points)):
            times.append(at + lead + index * interval)
        self.visible = True
        self._track = {'kind': 'path', 'points': points, 'times': times, 'start': at, 'end': times[-1]}
        return times[-1]

    def sample(self, at):
        if not self.visible:
            return HIDDEN
        position = self.position(at)
        if position is None:
            return HIDDEN

        trail = ()
        trail_width = 0.0
        trail_color = TRAIL_BRIGHT
        track = self._track
        if track is not None and track['kind'] == 'path':
            linger = at - track['end']
            if linger <= TRAIL_LINGER:
                times, points = track['times'], track['points']
                upto = bisect_right(times, at)
                path = list(points[:upto])
                if at > track['start']:
                    if not path or abs(path[-1][0] - position[0]) > 0.01 or abs(path[-1][1] - position[1]) > 0.01:
                        path.append(position)
                if len(path) >= 2:
                    fade = 0.0 if linger <= 0 else min(1.0, linger / TRAIL_LINGER)
                    trail = tuple(path)
                    trail_width = 4.2 - 2.4 * fade
                    trail_color = _mix(TRAIL_BRIGHT, TRAIL_DIM, fade)

        pulses, alive, press = [], [], 0.0
        for pulse in self._pulses:
            age = at - pulse['start']
            if age < 0:
                alive.append(pulse)
                continue
            # Absorb floating-point drift when a frame lands on the expiry edge.
            if age >= pulse['duration'] - 1e-9:
                continue
            alive.append(pulse)
            u = age / pulse['duration']
            if age < PRESS_S and not pulse['kind'].startswith('scroll_'):
                press = max(press, math.sin(math.pi * age / PRESS_S))
            radius = pulse['r0'] + (pulse['r1'] - pulse['r0']) * (1 - (1 - u) ** 2)
            pulses.append(HitPulse(x=pulse['x'], y=pulse['y'], radius=radius,
                                   width=max(0.8, pulse['width'] * (1.0 - u) + 0.6),
                                   color=_mix(RING_BRIGHT, RING_DIM, u), kind=pulse['kind'], progress=u))
        self._pulses = alive
        return CursorFrame(visible=True, x=position[0], y=position[1], trail=trail,
                           trail_width=trail_width, trail_color=trail_color, pulses=tuple(pulses), press=press)


class NullCursor:
    """No-op interface used in tests and if this desktop cannot host the overlay."""

    def begin(self): pass
    def end(self): pass
    def move_to(self, x, y): pass
    def hit(self, x, y, kind='click'): pass
    def follow(self, points, *, lead=0.015, interval=0.01): pass
    def suspend(self, timeout=0.0): return True
    def resume(self): pass


def _virtual_bounds(root):
    """Physical virtual-desktop bounds, falling back to Tk's primary screen."""
    try:
        user32 = ctypes.windll.user32
        bounds = tuple(int(user32.GetSystemMetrics(index)) for index in (76, 77, 78, 79))
        if bounds[2] > 0 and bounds[3] > 0:
            return bounds
    except (AttributeError, OSError):
        pass
    return 0, 0, int(root.winfo_screenwidth()), int(root.winfo_screenheight())


def _make_click_through(hwnd):
    """Exclude the pointer window from hit testing, activation and the taskbar."""
    user32 = ctypes.windll.user32
    get = user32.GetWindowLongPtrW
    put = user32.SetWindowLongPtrW
    get.restype = ctypes.c_ssize_t
    get.argtypes = (wintypes.HWND, ctypes.c_int)
    put.restype = ctypes.c_ssize_t
    put.argtypes = (wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t)
    gwl_exstyle = -20
    # Tk owns WS_EX_LAYERED for its ``-transparentcolor`` window. Adding that bit
    # ourselves before Tk maps the window leaves the canvas invisible, so only
    # add the interaction styles here.
    wanted = 0x00000020 | 0x00000080 | 0x08000000  # TRANSPARENT | TOOLWINDOW | NOACTIVATE
    previous = get(hwnd, gwl_exstyle)
    if not previous & wanted == wanted:
        put(hwnd, gwl_exstyle, previous | wanted)
    return (get(hwnd, gwl_exstyle) & wanted) == wanted


def toplevel_handle(window):
    """Tk's ``winfo_id`` is its child window. Windows applies activation and hit testing to the real one around it."""
    get = ctypes.windll.user32.GetAncestor
    get.argtypes = (wintypes.HWND, wintypes.UINT)
    get.restype = wintypes.HWND
    child = int(window.winfo_id())
    return int(get(child, 2) or child)  # GA_ROOT


def transparent_layer(root, origin, size, alpha=1):
    """A hidden window over the whole desktop with an empty canvas; the user's mouse goes through it.

    Returns (window, canvas, handle), or None for the handle when Windows refuses the click-through style.
    """
    import tkinter as tk
    window = tk.Toplevel(root)
    window.withdraw()
    window.overrideredirect(True)
    window.configure(bg=CHROMA)
    window.attributes('-topmost', True)
    window.attributes('-transparentcolor', CHROMA)
    if alpha < 1:
        window.attributes('-alpha', alpha)
    width, height = size
    window.geometry(f'{width}x{height}+{origin[0]}+{origin[1]}')
    canvas = tk.Canvas(window, width=width, height=height, bg=CHROMA, highlightthickness=0, bd=0, takefocus=0)
    canvas.pack(fill='both', expand=True)
    window.update_idletasks()
    hwnd = toplevel_handle(window)
    if not _make_click_through(int(window.winfo_id())) or not _make_click_through(hwnd):
        window.destroy()
        hwnd = None
    return window, canvas, hwnd


class CursorOverlay:
    """Thread-safe producer facade for the pointer, its click rings and the trail of a drag.

    Public methods are safe to call from voice worker threads. They only enqueue
    intents; the Tk main thread owns every widget call in ``_pump``.
    """

    def __init__(self, root, *, clock=time.monotonic, frame_ms=FRAME_MS):
        import tkinter as tk
        user32 = ctypes.windll.user32
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.SetForegroundWindow.argtypes = (wintypes.HWND,)
        user32.SetForegroundWindow.restype = wintypes.BOOL
        previous_foreground = user32.GetForegroundWindow()
        self._tk = tk
        self._root = root
        self._clock = clock
        self._frame_ms = frame_ms
        self._events = SimpleQueue()
        self._owner = threading.get_ident()
        self._closed = False
        self._suspended = False
        self._shown = self._trail_shown = False
        self.failure = None
        try:
            self._scale = max(1.0, user32.GetDpiForSystem() / 96)
        except (AttributeError, OSError):
            self._scale = 1.0
        self._heads = [pointer_picture(self._scale * POINTER_SIZE, 1 - .13 * step / (PRESS_STEPS - 1))
                       for step in range(PRESS_STEPS)]
        self._ring_pictures = {}
        self.model = CursorModel()
        bounds = _virtual_bounds(root)
        self.origin = bounds[:2]
        width, height = bounds[2:]
        self._width, self._height = width, height

        self.window, self.canvas, self._trail_hwnd = transparent_layer(root, self.origin, (width, height))
        window = self.window
        if self._trail_hwnd is None:
            raise OSError('transparent pointer window is unavailable')
        # Merely constructing a withdrawn Toplevel can make Tk its foreground
        # window. Give that focus straight back so listening still leaves the
        # user's editor/chat focused, exactly like the background input itself.
        if previous_foreground and user32.GetForegroundWindow() == self._trail_hwnd \
                and previous_foreground != self._trail_hwnd:
            user32.SetForegroundWindow(previous_foreground)
        self.rings = [Sprite() for _ in range(RINGS)]
        self.pointer = Sprite()
        self._hwnd = self.pointer.hwnd
        window.bind('<Destroy>', lambda event: self._close_sprites() if event.widget is window else None)
        window.after(frame_ms, self._pump)

    # -- producer side (voice worker / Tk thread) ----------------------------------------
    def _put(self, event):
        if not self._closed:
            self._events.put(event)

    def begin(self): self._put(('begin', self._clock()))
    def end(self): self._put(('end', self._clock()))
    def move_to(self, x, y): self._put(('move', float(x), float(y), self._clock()))
    def hit(self, x, y, kind='click'): self._put(('hit', float(x), float(y), self._clock(), kind))
    def follow(self, points, *, lead=0.015, interval=0.01):
        self._put(('follow', [(float(x), float(y)) for x, y in points],
                   self._clock(), float(lead), float(interval)))

    def suspend(self, timeout=1.5):
        """Wait until the Tk thread has hidden the overlay before a screenshot."""
        if self._closed:
            return True
        if threading.get_ident() == self._owner:
            self._suspended = True
            self._hide_window()
            return True
        done = threading.Event()
        self._put(('__suspend__', done))
        return done.wait(timeout)

    def resume(self):
        self._put(('__resume__',))

    # -- consumer side (Tk thread only) ---------------------------------------------------
    def _close_sprites(self):
        for sprite in (self.pointer, *self.rings):
            sprite.close()

    def _hide_window(self):
        for sprite in (self.pointer, *self.rings):
            sprite.hide()
        self._show_trail(False)
        self._shown = False

    def _show_trail(self, wanted):
        """The window of the trail covers the whole desktop, so it is there only while something is dragged."""
        if wanted and not self._trail_shown:
            # Tk owns the window's mapped state. deiconify maps it again without
            # activating it because WS_EX_NOACTIVATE was applied while withdrawn.
            self.window.deiconify()
            _make_click_through(self._trail_hwnd)
        elif self._trail_shown and not wanted:
            self.canvas.delete('all')
            self.window.withdraw()
        self._trail_shown = wanted

    def _pump(self):
        if self._closed:
            return
        try:
            while True:
                try:
                    event = self._events.get_nowait()
                except Empty:
                    break
                tag = event[0]
                if tag == '__suspend__':
                    self._suspended = True
                    self._hide_window()
                    event[1].set()
                elif tag == '__resume__':
                    self._suspended = False
                elif tag == 'begin':
                    self.model.begin(event[1])
                elif tag == 'end':
                    self.model.end(event[1])
                elif tag == 'move':
                    self.model.move_to(event[1], event[2], event[3])
                elif tag == 'hit':
                    self.model.hit(event[1], event[2], event[3], event[4])
                elif tag == 'follow':
                    self.model.follow(event[1], event[2], lead=event[3], interval=event[4])
            frame = self.model.sample(self._clock())
            if self._suspended or not frame.visible:
                self._hide_window()
            else:
                self._render(frame)
                self._shown = True
            self.window.after(self._frame_ms, self._pump)
        except (self._tk.TclError, OSError) as exc:
            self.failure = exc
            self._closed = True
            self._close_sprites()

    def _ring(self, pulse):
        """The picture of a ring; a few steps are enough for the eye and are drawn only once."""
        step = round(pulse.progress * 14)
        key = (pulse.kind == 'right_click', step)
        if key not in self._ring_pictures:
            self._ring_pictures[key] = ring_picture(pulse.radius, pulse.width, pulse.color,
                                                    max(0.0, 1 - step / 14) ** .7, self._scale * RING_SIZE)
        return self._ring_pictures[key]

    def _render(self, frame):
        trail = len(frame.trail) >= 2
        if trail:
            canvas, (ox, oy) = self.canvas, self.origin
            canvas.delete('all')
            coords = [value for x, y in frame.trail for value in (x - ox, y - oy)]
            canvas.create_line(*coords, fill=frame.trail_color, width=frame.trail_width * self._scale,
                               capstyle='round', joinstyle='round')
        self._show_trail(trail)
        newest = frame.pulses[-RINGS:]
        for sprite, pulse in zip(self.rings, newest):
            picture = self._ring(pulse)
            sprite.place(picture, pulse.x - picture.width / 2, pulse.y - picture.height / 2)
        for sprite in self.rings[len(newest):]:
            sprite.hide()
        picture, tip_x, tip_y = self._heads[round(frame.press * (PRESS_STEPS - 1))]
        self.pointer.place(picture, frame.x - tip_x, frame.y - tip_y)
