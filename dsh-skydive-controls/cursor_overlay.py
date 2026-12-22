"""Blue agent-pointer overlay for background mouse actions.

The real mouse is never moved. Voice worker threads submit timestamped pointer
intents; only the Tk thread paints them in a transparent, click-through window.
The model at the top is pure geometry so its timing can be tested without a GUI.
"""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
import math
from queue import Empty, SimpleQueue
import threading
import time


# Palette: the pointer is unmistakably blue, with a light edge for dark targets.
POINTER_FILL = '#2388ff'
POINTER_EDGE = '#f2f8ff'
POINTER_SHADE = '#071a35'
POINTER_GLOSS = '#9fd3ff'
TRAIL_BRIGHT = '#5ab8ff'
TRAIL_DIM = '#1d5ec7'
RING_BRIGHT = '#cfeaff'
RING_DIM = '#1a6fe6'

# Chroma key for Tk's fully transparent pixels. None of the drawing colours use it.
CHROMA = '#010203'
FRAME_MS = 16
TRAIL_LINGER = 0.22

_ARROW = ((0, 0), (0, 29), (7, 23), (12, 35), (18, 32), (13, 21), (22, 21))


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
        return min(0.16, max(0.07, distance / 2500.0))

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

        pulses = []
        alive = []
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
            radius = pulse['r0'] + (pulse['r1'] - pulse['r0']) * (1 - (1 - u) ** 2)
            pulses.append(HitPulse(x=pulse['x'], y=pulse['y'], radius=radius,
                                   width=max(0.8, pulse['width'] * (1.0 - u) + 0.6),
                                   color=_mix(RING_BRIGHT, RING_DIM, u), kind=pulse['kind'], progress=u))
        self._pulses = alive
        return CursorFrame(visible=True, x=position[0], y=position[1], trail=trail,
                           trail_width=trail_width, trail_color=trail_color, pulses=tuple(pulses))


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
        import ctypes
        user32 = ctypes.windll.user32
        bounds = tuple(int(user32.GetSystemMetrics(index)) for index in (76, 77, 78, 79))
        if bounds[2] > 0 and bounds[3] > 0:
            return bounds
    except (AttributeError, OSError):
        pass
    return 0, 0, int(root.winfo_screenwidth()), int(root.winfo_screenheight())


def _make_click_through(hwnd):
    """Exclude the pointer window from hit testing, activation and the taskbar."""
    import ctypes
    from ctypes import wintypes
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


class CursorOverlay:
    """Thread-safe producer facade for one transparent Tk pointer window.

    Public methods are safe to call from voice worker threads. They only enqueue
    intents; the Tk main thread owns every widget call in ``_pump``.
    """

    def __init__(self, root, *, clock=time.monotonic, frame_ms=FRAME_MS):
        import ctypes
        from ctypes import wintypes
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
        self._shown = False
        self.failure = None
        self.model = CursorModel()
        bounds = _virtual_bounds(root)
        self.origin = bounds[:2]
        width, height = bounds[2:]
        self._width, self._height = width, height

        window = self.window = tk.Toplevel(root)
        window.withdraw()
        window.overrideredirect(True)
        window.configure(bg=CHROMA)
        window.attributes('-topmost', True)
        window.attributes('-transparentcolor', CHROMA)
        window.geometry(f'{width}x{height}+{self.origin[0]}+{self.origin[1]}')
        self.canvas = tk.Canvas(window, width=width, height=height, bg=CHROMA,
                                highlightthickness=0, bd=0, takefocus=0)
        self.canvas.pack(fill='both', expand=True)
        window.update_idletasks()
        # Tk's winfo_id is its child window. Windows applies activation and
        # hit-testing rules to the real top-level wrapper around it.
        child = int(window.winfo_id())
        get_ancestor = user32.GetAncestor
        get_ancestor.argtypes = (wintypes.HWND, wintypes.UINT)
        get_ancestor.restype = wintypes.HWND
        self._hwnd = int(get_ancestor(child, 2) or child)  # GA_ROOT
        if not _make_click_through(child) or not _make_click_through(self._hwnd):
            window.destroy()
            raise OSError('transparent pointer window is unavailable')
        # Merely constructing a withdrawn Toplevel can make Tk its foreground
        # window. Give that focus straight back so listening still leaves the
        # user's editor/chat focused, exactly like the background input itself.
        if previous_foreground and user32.GetForegroundWindow() == self._hwnd \
                and previous_foreground != self._hwnd:
            user32.SetForegroundWindow(previous_foreground)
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
    def _hide_window(self):
        if self._shown:
            self.canvas.delete('all')
            self.window.withdraw()
            self._shown = False

    def _show_window(self):
        if not self._shown:
            # Tk owns the window's mapped state. deiconify maps it again without
            # activating it because WS_EX_NOACTIVATE was applied while withdrawn.
            self.window.deiconify()
            _make_click_through(self._hwnd)
            self._shown = True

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
                self._show_window()
                self._render(frame)
            self.window.after(self._frame_ms, self._pump)
        except self._tk.TclError as exc:
            self.failure = exc
            self._closed = True

    def _render(self, frame):
        canvas = self.canvas
        canvas.delete('all')
        ox, oy = self.origin
        if len(frame.trail) >= 2:
            coords = []
            for x, y in frame.trail:
                coords.extend((x - ox, y - oy))
            canvas.create_line(*coords, fill=frame.trail_color, width=frame.trail_width,
                               capstyle='round', joinstyle='round')
        for pulse in frame.pulses:
            x, y, radius = pulse.x - ox, pulse.y - oy, pulse.radius
            canvas.create_oval(x - radius, y - radius, x + radius, y + radius,
                               outline=pulse.color, width=pulse.width)
        x, y = frame.x - ox, frame.y - oy
        shadow = []
        for dx, dy in _ARROW:
            shadow.extend((x + dx + 2.0, y + dy + 2.2))
        canvas.create_polygon(*shadow, fill=POINTER_SHADE, outline=POINTER_SHADE,
                              width=2.5, joinstyle='round')
        points = []
        for dx, dy in _ARROW:
            points.extend((x + dx, y + dy))
        canvas.create_polygon(*points, fill=POINTER_FILL, outline=POINTER_EDGE,
                              width=1.5, joinstyle='round')
        canvas.create_line(x + 3.0, y + 4.6, x + 3.0, y + 22.0,
                           fill=POINTER_GLOSS, width=1.2, capstyle='round')
