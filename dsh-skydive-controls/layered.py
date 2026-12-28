"""Small windows with smooth, half-transparent edges: the pointer, its click rings and the shadow of the bar.

Tk can only make single colours fully transparent, which leaves jagged edges. These windows take an RGBA picture
and hand it to Windows with its transparency. They never take a click, the keyboard or a place on the taskbar.
Create and use them on one thread that handles window messages (the Tk thread).
"""
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import math
import threading

from PIL import Image, ImageChops, ImageDraw, ImageFilter

BLUE_TOP, BLUE_END = '#3cc4ff', '#2560f0'
# The pointer in design units, its tip near (0, 0): a plump arrow head without a tail and with round corners.
HEAD = ((4.4, 4.4), (23.6, 11.6), (13.8, 15.2), (9.8, 25.4))
ROUND, EDGE = 3.4, 1.7
# layered, click-through, tool window, no focus, topmost
STYLES = 0x00080000 | 0x00000020 | 0x00000080 | 0x08000000 | 0x00000008


class _Blend(ctypes.Structure):
    _fields_ = [('op', ctypes.c_byte), ('flags', ctypes.c_byte), ('alpha', ctypes.c_ubyte), ('format', ctypes.c_byte)]


class _Header(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('width', wintypes.LONG), ('height', wintypes.LONG),
                ('planes', wintypes.WORD),
                ('bits', wintypes.WORD), ('compression', wintypes.DWORD), ('image', wintypes.DWORD),
                ('x', wintypes.LONG),
                ('y', wintypes.LONG), ('used', wintypes.DWORD), ('important', wintypes.DWORD)]


def _api():
    user, gdi = ctypes.WinDLL('user32'), ctypes.WinDLL('gdi32')  # own copies, so these types affect nobody else
    handle = wintypes.HANDLE
    user.CreateWindowExW.argtypes = (wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                     *[ctypes.c_int] * 4,
                                     handle, handle, handle, ctypes.c_void_p)
    user.CreateWindowExW.restype = handle
    user.UpdateLayeredWindow.argtypes = (handle, handle, ctypes.c_void_p, ctypes.c_void_p, handle, ctypes.c_void_p,
                                         wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)
    user.SetWindowPos.argtypes = (handle, handle, *[ctypes.c_int] * 4, wintypes.UINT)
    user.ShowWindow.argtypes = (handle, ctypes.c_int)
    user.DestroyWindow.argtypes = (handle,)
    gdi.CreateCompatibleDC.argtypes, gdi.CreateCompatibleDC.restype = (handle,), handle
    gdi.CreateDIBSection.argtypes = (handle, ctypes.c_void_p, wintypes.UINT, ctypes.c_void_p, handle, wintypes.DWORD)
    gdi.CreateDIBSection.restype = handle
    gdi.SelectObject.argtypes, gdi.SelectObject.restype = (handle, handle), handle
    gdi.DeleteObject.argtypes = gdi.DeleteDC.argtypes = (handle,)
    return user, gdi


class Sprite:
    """One picture on the screen. ``place`` shows or moves it, ``hide`` takes it away."""

    def __init__(self):
        self._user, self._gdi = _api()
        self.hwnd = int(self._user.CreateWindowExW(STYLES, 'Static', None, 0x80000000, 0, 0, 1, 1, None, None, None,
                                                   None) or 0)
        if not self.hwnd:
            raise OSError('no layered window')
        self.shown, self._picture, self._at = False, None, None

    def place(self, picture, x, y, below=None):
        if not self.hwnd:
            return
        at = (round(x), round(y))
        if picture is not self._picture:
            self._paint(picture, at)
            self._picture, self._at = picture, at
        if at != self._at or below:
            # SWP: no size, no activation, and without a neighbour no change of the order
            self._user.SetWindowPos(self.hwnd, below, *at, 0, 0, 0x0001 | 0x0010 | (0 if below else 0x0004))
            self._at = at
        if not self.shown:
            self._user.ShowWindow(self.hwnd, 4)  # without activation
            self.shown = True

    def hide(self):
        if self.shown:
            self._user.ShowWindow(self.hwnd, 0)
            self.shown = False

    def close(self):
        if self.hwnd:
            self._user.DestroyWindow(self.hwnd)
        self.hwnd, self.shown = 0, False

    def _paint(self, picture, at):
        width, height = picture.size
        red, green, blue, alpha = picture.convert('RGBa').split()  # Windows wants premultiplied BGRA
        data = Image.merge('RGBA', (blue, green, red, alpha)).tobytes()
        header = _Header(ctypes.sizeof(_Header), width, -height, 1, 32)
        bits, gdi = ctypes.c_void_p(), self._gdi
        dc = gdi.CreateCompatibleDC(None)
        bitmap = gdi.CreateDIBSection(dc, ctypes.byref(header), 0, ctypes.byref(bits), None, 0)
        if not bitmap:
            gdi.DeleteDC(dc)
            raise OSError('no picture memory')
        try:
            ctypes.memmove(bits, data, len(data))
            old = gdi.SelectObject(dc, bitmap)
            where, size, origin, blend = (wintypes.POINT(*at), wintypes.SIZE(width, height), wintypes.POINT(0, 0),
                                          _Blend(0, 0, 255, 1))
            done = self._user.UpdateLayeredWindow(self.hwnd, None, ctypes.byref(where), ctypes.byref(size), dc,
                                                  ctypes.byref(origin), 0, ctypes.byref(blend), 2)
            gdi.SelectObject(dc, old)
        finally:
            gdi.DeleteObject(bitmap)
            gdi.DeleteDC(dc)
        if not done:
            raise OSError('the picture could not be shown')


class Veil:
    """Lets questions like "what is at this point?" pass through one window of our own.

    The model never sees the bar, so it may want to press something under it. The window has to be a layered one.
    """

    def __init__(self, hwnd):
        self.hwnd, self._lock, self._users = hwnd, threading.Lock(), 0
        self._user = user = ctypes.WinDLL('user32')
        user.GetWindowLongW.argtypes, user.SetWindowLongW.argtypes = ((wintypes.HWND, ctypes.c_int),
                (wintypes.HWND, ctypes.c_int, wintypes.LONG))
        user.GetWindowRect.argtypes = (wintypes.HWND, ctypes.c_void_p)

    def _covers(self, x, y):
        box = wintypes.RECT()
        return (bool(self._user.GetWindowRect(self.hwnd, ctypes.byref(box))) and box.left <= x < box.right
                and box.top <= y < box.bottom)

    def _pass(self, change):
        with self._lock:
            before, self._users = self._users, self._users + change
            if bool(before) != bool(self._users):
                style = self._user.GetWindowLongW(self.hwnd, -20)
                self._user.SetWindowLongW(self.hwnd, -20, style | 0x20 if self._users else style & ~0x20)

    @contextmanager
    def __call__(self, x, y):
        if not self._covers(x, y):
            yield
            return
        self._pass(1)
        try:
            yield
        finally:
            self._pass(-1)


def _rgb(colour):
    return tuple(int(colour[i:i + 2], 16) for i in (1, 3, 5))


def gradient(size, start, end, slant=1.0):
    """From the top left corner to the bottom right one; slant 0 goes straight down."""
    small = Image.new('RGB', (32, 32))
    a, b = _rgb(start), _rgb(end)
    small.putdata([tuple(round(p + (q - p) * (x * slant + y) / (31 * (1 + slant))) for p, q in zip(a, b))
                   for y in range(32) for x in range(32)])
    return small.resize(size, Image.BICUBIC)


def head_mask(size, unit, shift=(0.0, 0.0), grow=0.0, zoom=1.0):
    """The pointer shape as a smooth mask; ``unit`` is the number of pixels for one design unit."""
    big = Image.new('L', (size[0] * 4, size[1] * 4))
    draw, u = ImageDraw.Draw(big), unit * 4 * zoom
    points = [((x * u + shift[0] * unit * 4), (y * u + shift[1] * unit * 4)) for x, y in HEAD]
    radius = (ROUND + grow) * u
    draw.polygon(points, fill=255)
    for one, two in zip(points, points[1:] + points[:1]):
        draw.line((one, two), fill=255, width=round(2 * radius))
    for x, y in points:
        draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=255)
    # Blurring and sharpening again rounds the inner corner too.
    big = big.filter(ImageFilter.GaussianBlur(1.1 * u)).point(lambda v: max(0, min(255, (v - 128) * 9 + 128)))
    return big.resize(size, Image.LANCZOS)


def pointer_picture(scale=1.0, zoom=1.0):
    """(picture, x, y): the pointer with a white edge and a soft shadow; (x, y) is its tip inside the picture."""
    margin = 7
    side = math.ceil((27 + ROUND + EDGE + 2 * margin) * scale)
    size, shift = (side, side), (margin, margin)
    body, whole = (head_mask(size, scale, shift, grow, zoom) for grow in (0, EDGE))
    shadow = ImageChops.offset(whole, 0, round(1.6 * scale)).filter(ImageFilter.GaussianBlur(2.4 * scale))
    out = Image.new('RGBA', size, (9, 24, 58, 0))
    out.putalpha(shadow.point(lambda v: v * 95 // 255))
    out.alpha_composite(_filled(Image.new('RGB', size, '#ffffff'), whole))
    out.alpha_composite(_filled(gradient(size, BLUE_TOP, BLUE_END), body))
    tip = margin + 1.4  # the round corner starts a little inside the design square
    return out, tip * scale, tip * scale


ICON_FILL = .74  # as large as the other pictures on the taskbar look


def icon_picture(side):
    """The pointer alone with some room around it: the picture of the taskbar button (``pointer.ico``)."""
    low, high = min(min(p) for p in HEAD) - ROUND - EDGE, max(max(p) for p in HEAD) + ROUND + EDGE
    unit = side * ICON_FILL / (high - low)
    room = (side / unit - (high - low)) / 2
    wide = max(x for x, _ in HEAD) + ROUND + EDGE - low
    shift = (room - low + (high - low - wide) / 2, room - low)
    body, whole = (head_mask((side, side), unit, shift, grow) for grow in (0, EDGE))
    out = Image.new('RGBA', (side, side), (255, 255, 255, 0))
    out.alpha_composite(_filled(Image.new('RGB', (side, side), '#ffffff'), whole))
    out.alpha_composite(_filled(gradient((side, side), BLUE_TOP, BLUE_END), body))
    return out


def _filled(colours, mask):
    picture = colours.convert('RGBA')
    picture.putalpha(mask)
    return picture


def ring_picture(radius, width, colour, strength, scale=1.0):
    """A click ring: a line with a light halo and a faint filling. ``strength`` 1 is fresh, 0 is gone."""
    radius, width = radius * scale, width * scale
    side = math.ceil(2 * (radius + width + 3))
    big = Image.new('RGBA', (side * 3, side * 3), (*_rgb(colour), 0))
    draw, middle = ImageDraw.Draw(big), side * 1.5

    def circle(r, line, ink):
        r, line = r * 3, max(1, round(line * 3))
        draw.ellipse((middle - r, middle - r, middle + r, middle + r), outline=ink, width=line)
    r = radius * 3
    draw.ellipse((middle - r, middle - r, middle + r, middle + r), fill=(*_rgb(colour), round(44 * strength)))
    circle(radius + width / 2 + 1.2, width + 2.4, (255, 255, 255, round(120 * strength)))
    circle(radius + width / 2, width, (*_rgb(colour), round(235 * strength)))
    return big.resize((side, side), Image.LANCZOS)


def badge_picture(side, back):
    """The mark of the app: the pointer in white on a blue disc, on a plain background."""
    big = side * 4
    disc = Image.new('L', (big, big))
    ImageDraw.Draw(disc).ellipse((0, 0, big - 1, big - 1), fill=255)
    out = Image.new('RGB', (big, big), back)
    out.paste(gradient((big, big), BLUE_TOP, BLUE_END), (0, 0), disc)
    out.paste('#ffffff', (0, 0), head_mask((big, big), big / 48, (12.4, 12.0)))
    return out.resize((side, side), Image.LANCZOS)


def shadow_picture(size, margin, radius, fill, line, dark):
    """A rounded panel with a soft shadow around it, to lie under a window of exactly ``size``."""
    width, height = size
    whole = (width + 2 * margin, height + 2 * margin)
    big = Image.new('L', (whole[0] * 2, whole[1] * 2))
    box = (2 * margin, 2 * margin, 2 * (margin + width) - 1, 2 * (margin + height) - 1)
    ImageDraw.Draw(big).rounded_rectangle(box, 2 * radius, fill=255)
    panel = big.resize(whole, Image.LANCZOS)
    soft = ImageChops.offset(panel, 0, margin // 4).filter(ImageFilter.GaussianBlur(margin / 2.6))
    out = Image.new('RGBA', whole, (6, 14, 34, 0))
    out.putalpha(soft.point(lambda v: v * (150 if dark else 78) // 255))
    face = Image.new('RGB', (whole[0] * 2, whole[1] * 2), line)
    ImageDraw.Draw(face).rounded_rectangle(box, 2 * radius, fill=fill, outline=line, width=2)
    out.alpha_composite(_filled(face.resize(whole, Image.LANCZOS), panel))
    return out
