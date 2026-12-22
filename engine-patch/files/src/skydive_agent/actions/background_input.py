"""Background (non-intrusive) Win32 input delivery for MiniSkydive.

LOCAL PATCH -- added 2026-12-20 from a DeepSeek Harness session; not part of upstream MiniSkydive.

The stock ``WindowsExecutor`` injects every action with ``SendInput``: the user's real cursor jumps
to the target, synthetic keys mix into whatever the user is typing, and the click raises/activates
the target window.  This module delivers the same action verbs straight to the window under the
target point instead, so the user's cursor position, foreground window and keyboard state are
never touched:

* mouse:    ``PostMessageW`` of WM_MOUSEMOVE / WM_[LRM]BUTTONDOWN|UP|DBLCLK / WM_MOUSE[H]WHEEL in
            the target window's own client coordinates (DPI-virtualised legacy windows included).
            Caption buttons map to WM_SYSCOMMAND, because DefWindowProc's caption-button tracking
            loop would wait for the real mouse.
* keyboard: text as WM_CHAR (any Unicode: CJK, emoji surrogate pairs, symbols) and named keys as
            WM_KEYDOWN/WM_KEYUP, posted to the focus window of the window the agent last clicked.
            Modifier chords use Edit-control commands where possible and otherwise a short
            AttachThreadInput + SetKeyboardState window, synchronised with the target thread, so
            the target sees Ctrl/Shift/Alt without any real key going down.
* XAML / UWP / WinUI / WPF surfaces ignore posted mouse messages, so they are driven through UI
  Automation patterns (Invoke, Toggle, SelectionItem, ExpandCollapse, LegacyIAccessible, Value,
  Scroll) via ``comtypes`` when it is installed.

Limitations: the target must be visible on screen (the agent only sees the full-screen capture);
OLE drag-and-drop, Windows-key shell shortcuts and Alt+Tab need the real input stack, so they are
rejected with an explanatory error instead of silently taking over the user's mouse/keyboard.

Mode switch: ``SKYDIVE_INPUT_MODE=background`` (default) | ``foreground`` (stock SendInput path).
"""
from __future__ import annotations

import ctypes
import math
import os
import sys
import threading
import time
from typing import Any, Callable

INPUT_MODE_ENV = "SKYDIVE_INPUT_MODE"
KEYBOARD_TARGET_TTL_S = 180.0  # forget the last clicked window after 3 idle minutes


def input_mode() -> str:
    raw = (os.environ.get(INPUT_MODE_ENV) or "background").strip().lower()
    return "foreground" if raw in ("foreground", "sendinput", "system", "legacy") else "background"


def background_enabled() -> bool:
    return sys.platform == "win32" and input_mode() == "background"


class BackgroundInputError(RuntimeError):
    """Raised when an action cannot be delivered without taking over the user's real input."""


# --------------------------------------------------------------------------------------- Win32
WM_NULL = 0x0000
WM_CLOSE = 0x0010
WM_GETTEXT = 0x000D
WM_GETTEXTLENGTH = 0x000E
WM_NCHITTEST = 0x0084
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_CHAR = 0x0102
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105
WM_SYSCOMMAND = 0x0112
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_RBUTTONDBLCLK = 0x0206
WM_MBUTTONDOWN = 0x0207
WM_MBUTTONUP = 0x0208
WM_MBUTTONDBLCLK = 0x0209
WM_MOUSEWHEEL = 0x020A
WM_MOUSEHWHEEL = 0x020E
WM_CUT = 0x0300
WM_COPY = 0x0301
WM_PASTE = 0x0302
WM_UNDO = 0x0304
EM_SETSEL = 0x00B1

MK_LBUTTON = 0x0001
MK_RBUTTON = 0x0002
MK_MBUTTON = 0x0010
WHEEL_DELTA = 120

HTERROR = -2
HTTRANSPARENT = -1
HTNOWHERE = 0
HTCLIENT = 1
HTCAPTION = 2
HTMINBUTTON = 8
HTMAXBUTTON = 9
HTCLOSE = 20
SC_MINIMIZE = 0xF020
SC_MAXIMIZE = 0xF030
SC_CLOSE = 0xF060
SC_RESTORE = 0xF120

GA_ROOT = 2
GWL_EXSTYLE = -20
GCL_STYLE = -26
CS_DBLCLKS = 0x0008
WS_EX_TRANSPARENT = 0x00000020
WS_EX_LAYERED = 0x00080000
CWP_SKIPINVISIBLE = 0x0001
CWP_SKIPDISABLED = 0x0002
CWP_SKIPTRANSPARENT = 0x0004
SMTO_ABORTIFHUNG = 0x0002
MAPVK_VK_TO_VSC = 0
DWMWA_CLOAKED = 14
DPI_AWARENESS_PER_MONITOR_AWARE = 2
ERROR_ACCESS_DENIED = 5

VK_TAB = 0x09
VK_RETURN = 0x0D
VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12
VK_LWIN = 0x5B
VK_RWIN = 0x5C
VK_F4 = 0x73
VK_F10 = 0x79
VK_LSHIFT = 0xA0
VK_LCONTROL = 0xA2
VK_LMENU = 0xA4
MODIFIER_ORDER = (VK_CONTROL, VK_SHIFT, VK_MENU, VK_LWIN, VK_RWIN)
_MODIFIER_SIDES = {VK_SHIFT: VK_LSHIFT, VK_CONTROL: VK_LCONTROL, VK_MENU: VK_LMENU}
# Keys whose scan codes carry the "extended" flag (bit 24 of the key-message lParam)
_EXTENDED_VKS = frozenset({0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x5B, 0x5C, 0x5D, 0x6F, 0x90})

BUTTONS: dict[str, tuple[int, int, int, int]] = {
    "left": (WM_LBUTTONDOWN, WM_LBUTTONUP, WM_LBUTTONDBLCLK, MK_LBUTTON),
    "right": (WM_RBUTTONDOWN, WM_RBUTTONUP, WM_RBUTTONDBLCLK, MK_RBUTTON),
    "middle": (WM_MBUTTONDOWN, WM_MBUTTONUP, WM_MBUTTONDBLCLK, MK_MBUTTON),
}

# Window classes whose content ignores posted mouse messages (UWP / XAML islands / WinUI / WPF).
_UIA_CLASSES = frozenset(
    {
        "ApplicationFrameWindow",
        "ApplicationFrameInputSinkWindow",
        "ApplicationFrameTitleBarWindow",
        "XamlExplorerHostIslandWindow",
    }
)
_UIA_CLASS_PREFIXES = ("Windows.UI.", "Microsoft.UI.", "HwndWrapper[")

_OWN_PID = os.getpid()

if sys.platform == "win32":
    from ctypes import wintypes

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    try:
        _dwmapi: Any = ctypes.WinDLL("dwmapi")
    except OSError:  # pragma: no cover - DWM is always present on Windows 10/11
        _dwmapi = None

    class GUITHREADINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("flags", wintypes.DWORD),
            ("hwndActive", wintypes.HWND),
            ("hwndFocus", wintypes.HWND),
            ("hwndCapture", wintypes.HWND),
            ("hwndMenuOwner", wintypes.HWND),
            ("hwndMoveSize", wintypes.HWND),
            ("hwndCaret", wintypes.HWND),
            ("rcCaret", wintypes.RECT),
        ]

    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _fn(dll: Any, name: str, restype: Any, *argtypes: Any) -> Any:
        f = getattr(dll, name, None)
        if f is not None:
            f.restype = restype
            f.argtypes = list(argtypes)
        return f

    _HWND = wintypes.HWND
    _UINT = wintypes.UINT
    _POINT = wintypes.POINT
    _RECT = wintypes.RECT
    _WindowFromPoint = _fn(_user32, "WindowFromPoint", _HWND, _POINT)
    _ChildWindowFromPointEx = _fn(_user32, "ChildWindowFromPointEx", _HWND, _HWND, _POINT, _UINT)
    _GetAncestor = _fn(_user32, "GetAncestor", _HWND, _HWND, _UINT)
    _GetWindowThreadProcessId = _fn(
        _user32, "GetWindowThreadProcessId", wintypes.DWORD, _HWND, ctypes.POINTER(wintypes.DWORD)
    )
    _GetClassNameW = _fn(_user32, "GetClassNameW", ctypes.c_int, _HWND, wintypes.LPWSTR, ctypes.c_int)
    _GetWindowTextW = _fn(_user32, "GetWindowTextW", ctypes.c_int, _HWND, wintypes.LPWSTR, ctypes.c_int)
    _IsWindow = _fn(_user32, "IsWindow", wintypes.BOOL, _HWND)
    _IsWindowVisible = _fn(_user32, "IsWindowVisible", wintypes.BOOL, _HWND)
    _IsIconic = _fn(_user32, "IsIconic", wintypes.BOOL, _HWND)
    _IsZoomed = _fn(_user32, "IsZoomed", wintypes.BOOL, _HWND)
    _ScreenToClient = _fn(_user32, "ScreenToClient", wintypes.BOOL, _HWND, ctypes.POINTER(_POINT))
    _GetWindowRect = _fn(_user32, "GetWindowRect", wintypes.BOOL, _HWND, ctypes.POINTER(_RECT))
    _EnumWindows = _fn(_user32, "EnumWindows", wintypes.BOOL, WNDENUMPROC, wintypes.LPARAM)
    _PostMessageW = _fn(_user32, "PostMessageW", wintypes.BOOL, _HWND, _UINT, wintypes.WPARAM, wintypes.LPARAM)
    _SendMessageTimeoutW = _fn(
        _user32,
        "SendMessageTimeoutW",
        wintypes.LPARAM,
        _HWND,
        _UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
        _UINT,
        _UINT,
        ctypes.POINTER(ctypes.c_size_t),
    )
    _GetGUIThreadInfo = _fn(_user32, "GetGUIThreadInfo", wintypes.BOOL, wintypes.DWORD, ctypes.POINTER(GUITHREADINFO))
    _GetForegroundWindow = _fn(_user32, "GetForegroundWindow", _HWND)
    _GetCursorPos = _fn(_user32, "GetCursorPos", wintypes.BOOL, ctypes.POINTER(_POINT))
    _MapVirtualKeyW = _fn(_user32, "MapVirtualKeyW", _UINT, _UINT, _UINT)
    _AttachThreadInput = _fn(_user32, "AttachThreadInput", wintypes.BOOL, wintypes.DWORD, wintypes.DWORD, wintypes.BOOL)
    _GetKeyboardState = _fn(_user32, "GetKeyboardState", wintypes.BOOL, ctypes.POINTER(ctypes.c_ubyte))
    _SetKeyboardState = _fn(_user32, "SetKeyboardState", wintypes.BOOL, ctypes.POINTER(ctypes.c_ubyte))
    _GetCurrentThreadId = _fn(_kernel32, "GetCurrentThreadId", wintypes.DWORD)
    _SetForegroundWindow = _fn(_user32, "SetForegroundWindow", wintypes.BOOL, _HWND)
    _GetWindowDpiAwarenessContext = _fn(_user32, "GetWindowDpiAwarenessContext", ctypes.c_void_p, _HWND)
    _GetAwarenessFromDpiAwarenessContext = _fn(_user32, "GetAwarenessFromDpiAwarenessContext", ctypes.c_int, ctypes.c_void_p)
    _SetThreadDpiAwarenessContext = _fn(_user32, "SetThreadDpiAwarenessContext", ctypes.c_void_p, ctypes.c_void_p)
    _PhysicalToLogicalPointForPerMonitorDPI = _fn(
        _user32, "PhysicalToLogicalPointForPerMonitorDPI", wintypes.BOOL, _HWND, ctypes.POINTER(_POINT)
    )
    _GetWindowLongPtrW = _fn(_user32, "GetWindowLongPtrW", ctypes.c_ssize_t, _HWND, ctypes.c_int) or _fn(
        _user32, "GetWindowLongW", ctypes.c_long, _HWND, ctypes.c_int
    )
    _GetClassLongPtrW = _fn(_user32, "GetClassLongPtrW", ctypes.c_size_t, _HWND, ctypes.c_int) or _fn(
        _user32, "GetClassLongW", ctypes.c_ulong, _HWND, ctypes.c_int
    )
    if _dwmapi is not None:
        _DwmGetWindowAttribute = _fn(
            _dwmapi, "DwmGetWindowAttribute", ctypes.c_long, _HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD
        )
    else:  # pragma: no cover
        _DwmGetWindowAttribute = None


def _h(value: Any) -> int:
    return int(value or 0)


def _lp(x: int, y: int) -> int:
    """MAKELPARAM with signed 16-bit packing (GET_X_LPARAM/GET_Y_LPARAM on the receiving side)."""
    return ((int(y) & 0xFFFF) << 16) | (int(x) & 0xFFFF)


def _class_name(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    return buf.value if hwnd and _GetClassNameW(hwnd, buf, 256) > 0 else ""


def _window_title(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    return buf.value if hwnd and _GetWindowTextW(hwnd, buf, 256) > 0 else ""


def _pid(hwnd: int) -> int:
    pid = wintypes.DWORD(0)
    _GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def _tid(hwnd: int) -> int:
    return int(_GetWindowThreadProcessId(hwnd, None))


def _root(hwnd: int) -> int:
    return _h(_GetAncestor(hwnd, GA_ROOT)) or hwnd


def _exstyle(hwnd: int) -> int:
    return int(_GetWindowLongPtrW(hwnd, GWL_EXSTYLE) or 0) & 0xFFFFFFFF


def _class_style(hwnd: int) -> int:
    return int(_GetClassLongPtrW(hwnd, GCL_STYLE) or 0) & 0xFFFFFFFF


def _cloaked(hwnd: int) -> bool:
    if _DwmGetWindowAttribute is None:
        return False
    val = wintypes.DWORD(0)
    try:
        hr = _DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(val), ctypes.sizeof(val))
    except OSError:
        return False
    return hr == 0 and val.value != 0


def uses_uia(class_name: str) -> bool:
    """True for UWP / XAML / WinUI / WPF hosts that ignore posted mouse messages."""
    return class_name in _UIA_CLASSES or class_name.startswith(_UIA_CLASS_PREFIXES)


def _post(hwnd: int, msg: int, wparam: int, lparam: int) -> None:
    if not _PostMessageW(hwnd, msg, wparam, lparam):
        err = ctypes.get_last_error()
        if err == ERROR_ACCESS_DENIED:
            raise BackgroundInputError(
                f"Windows blocked background input to window {_window_title(_root(hwnd))!r} "
                "(it runs elevated as Administrator; UIPI forbids posting to it)"
            )
        raise BackgroundInputError(f"PostMessage(0x{msg:04X}) to window 0x{hwnd:X} failed (Win32 error {err})")


def _send(hwnd: int, msg: int, wparam: int = 0, lparam: int = 0, timeout_ms: int = 300) -> int | None:
    """SendMessageTimeout that never hangs on a frozen target; returns None on timeout/failure."""
    res = ctypes.c_size_t(0)
    if not _SendMessageTimeoutW(hwnd, msg, wparam, lparam, SMTO_ABORTIFHUNG, timeout_ms, ctypes.byref(res)):
        return None
    return ctypes.c_ssize_t(res.value).value


def cursor_pos() -> tuple[int, int]:
    pt = _POINT()
    _GetCursorPos(ctypes.byref(pt))
    return int(pt.x), int(pt.y)


def foreground_window() -> int:
    return _h(_GetForegroundWindow())


def _undo_focus_steal(prev_fg: int, target_root: int, *, watch_s: float = 0.3) -> bool:
    """If driving ``target_root`` made that same window jump to the foreground (UWP apps do this
    for some UI Automation calls), hand keyboard focus straight back to the user's window.

    Only reverts a steal by the *same* window the agent acted on; a brand-new window (dialog,
    newly opened app) is left alone so the agent can see it.  Returns True when focus was restored.
    """
    if not prev_fg or not target_root or _root(prev_fg) == target_root:
        return False
    end = time.monotonic() + watch_s
    while True:
        cur = foreground_window()
        if cur and cur != prev_fg and _root(cur) == target_root:
            break
        if time.monotonic() >= end:
            return False
        time.sleep(0.02)
    if not _IsWindow(prev_fg):
        return False
    me = _GetCurrentThreadId()
    other = _tid(cur)
    attached = bool(other and other != me and _AttachThreadInput(me, other, True))
    try:
        _SetForegroundWindow(prev_fg)
    finally:
        if attached:
            _AttachThreadInput(me, other, False)
    return foreground_window() == prev_fg


# ---------------------------------------------------------------------------- window geometry
def _skip_toplevel(hwnd: int) -> bool:
    if not _IsWindowVisible(hwnd) or _IsIconic(hwnd):
        return True
    if _pid(hwnd) == _OWN_PID:
        return True  # never click our own floating bar / overlay
    ex = _exstyle(hwnd)
    if (ex & WS_EX_TRANSPARENT) and (ex & WS_EX_LAYERED):
        return True  # click-through layer (ink overlays, notification shadows)
    return _cloaked(hwnd)


def _deepest_child(hwnd: int, px: int, py: int) -> int:
    cur = hwnd
    for _ in range(32):
        pt = _POINT(px, py)
        if not _ScreenToClient(cur, ctypes.byref(pt)):
            break
        child = _h(_ChildWindowFromPointEx(cur, pt, CWP_SKIPINVISIBLE | CWP_SKIPDISABLED | CWP_SKIPTRANSPARENT))
        if not child or child == cur:
            break
        cur = child
    return cur


def window_at(px: int, py: int) -> int:
    """Deepest window under physical screen point (px, py), ignoring our own process windows."""
    hwnd = _h(_WindowFromPoint(_POINT(px, py)))
    if hwnd and _pid(_root(hwnd)) != _OWN_PID:
        return hwnd
    found: list[int] = []

    def _cb(h: Any, _lp_: Any) -> bool:
        h = _h(h)
        if _skip_toplevel(h):
            return True
        r = _RECT()
        if _GetWindowRect(h, ctypes.byref(r)) and r.left <= px < r.right and r.top <= py < r.bottom:
            found.append(h)
            return False
        return True

    _EnumWindows(WNDENUMPROC(_cb), 0)
    return _deepest_child(found[0], px, py) if found else 0


def _awareness(hwnd: int) -> int:
    if _GetWindowDpiAwarenessContext is None or _GetAwarenessFromDpiAwarenessContext is None:
        return DPI_AWARENESS_PER_MONITOR_AWARE
    ctx = _GetWindowDpiAwarenessContext(hwnd)
    if not ctx:
        return DPI_AWARENESS_PER_MONITOR_AWARE
    return int(_GetAwarenessFromDpiAwarenessContext(ctx))


def to_window_coords(hwnd: int, px: int, py: int) -> tuple[int, int, int, int]:
    """Map a physical screen point into `hwnd`'s own space: (client_x, client_y, screen_x, screen_y).

    Per-monitor-aware windows use physical pixels.  DPI-unaware / system-aware windows are
    bitmap-scaled by Windows and expect *logical* coordinates in their mouse messages, so the
    point is converted with the window's own DPI context.
    """
    if _awareness(hwnd) == DPI_AWARENESS_PER_MONITOR_AWARE or _SetThreadDpiAwarenessContext is None:
        pt = _POINT(px, py)
        _ScreenToClient(hwnd, ctypes.byref(pt))
        return int(pt.x), int(pt.y), int(px), int(py)
    old = _SetThreadDpiAwarenessContext(_GetWindowDpiAwarenessContext(hwnd))
    try:
        spt = _POINT(px, py)
        if _PhysicalToLogicalPointForPerMonitorDPI is not None:
            _PhysicalToLogicalPointForPerMonitorDPI(hwnd, ctypes.byref(spt))
        cpt = _POINT(spt.x, spt.y)
        _ScreenToClient(hwnd, ctypes.byref(cpt))
        return int(cpt.x), int(cpt.y), int(spt.x), int(spt.y)
    finally:
        if old:
            _SetThreadDpiAwarenessContext(old)


def describe_point(px: int, py: int) -> dict[str, Any]:
    """Diagnostics for tests/logs: which window a background action at (px, py) would hit."""
    hwnd = window_at(px, py)
    if not hwnd:
        return {"hwnd": 0}
    root = _root(hwnd)
    cx, cy, sx, sy = to_window_coords(hwnd, px, py)
    cls = _class_name(hwnd)
    return {
        "hwnd": hwnd,
        "class": cls,
        "root": root,
        "root_class": _class_name(root),
        "root_title": _window_title(root),
        "pid": _pid(hwnd),
        "dpi_awareness": _awareness(hwnd),
        "client": (cx, cy),
        "screen_in_window_space": (sx, sy),
        "route": "uia" if uses_uia(cls) else "post",
    }


def _key_lparam(vk: int, *, up: bool, alt: bool = False) -> int:
    scan = int(_MapVirtualKeyW(vk, MAPVK_VK_TO_VSC)) & 0xFF
    lp = 1 | (scan << 16)
    if vk in _EXTENDED_VKS:
        lp |= 1 << 24
    if alt:
        lp |= 1 << 29
    if up:
        lp |= (1 << 30) | (1 << 31)
    return lp


def _wheel_wparam(delta: int) -> int:
    return (int(delta) & 0xFFFF) << 16


# --------------------------------------------------------------------------- UI Automation
_UIA_INVOKE = 10000
_UIA_VALUE = 10002
_UIA_SCROLL = 10004
_UIA_EXPAND = 10005
_UIA_SELITEM = 10010
_UIA_TOGGLE = 10015
_UIA_LEGACY = 10018
_SCROLL_SMALL_DEC = 1
_SCROLL_NONE = 2
_SCROLL_SMALL_INC = 4


class _Uia:
    """Lazy per-thread UI Automation client through comtypes (None when comtypes is missing)."""

    _lock = threading.Lock()
    _tls = threading.local()
    mod: Any = None
    unavailable: str | None = None

    @classmethod
    def client(cls) -> Any:
        if cls.unavailable is not None:
            return None
        uia = getattr(cls._tls, "uia", None)
        if uia is not None:
            return uia
        try:
            if not hasattr(sys, "coinit_flags"):
                sys.coinit_flags = 0  # type: ignore[attr-defined]  # COINIT_MULTITHREADED for comtypes' import-time init
            import comtypes  # type: ignore[import-not-found]
            import comtypes.client  # type: ignore[import-not-found]

            try:
                comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
            except Exception:
                pass  # already initialised on this thread; UIA works from either apartment
            with cls._lock:
                if cls.mod is None:
                    comtypes.client.GetModule("UIAutomationCore.dll")
                    from comtypes.gen import UIAutomationClient  # type: ignore[import-not-found]

                    cls.mod = UIAutomationClient
            uia = comtypes.CoCreateInstance(
                cls.mod.CUIAutomation._reg_clsid_,
                interface=cls.mod.IUIAutomation,
                clsctx=comtypes.CLSCTX_INPROC_SERVER,
            )
        except Exception as exc:  # comtypes missing or UIA unavailable
            cls.unavailable = f"{type(exc).__name__}: {exc}"
            return None
        cls._tls.uia = uia
        return uia

    @classmethod
    def element_at(cls, px: int, py: int) -> tuple[Any, Any]:
        uia = cls.client()
        if uia is None:
            return None, None
        try:
            el = uia.ElementFromPoint(cls.mod.tagPOINT(px, py))
        except Exception:
            return uia, None
        return uia, (el if el else None)

    @classmethod
    def pattern(cls, el: Any, pattern_id: int, iface_name: str) -> Any:
        try:
            unk = el.GetCurrentPattern(pattern_id)
            if not unk:
                return None
            return unk.QueryInterface(getattr(cls.mod, iface_name))
        except Exception:
            return None

    @classmethod
    def parent(cls, uia: Any, el: Any) -> Any:
        try:
            p = uia.ControlViewWalker.GetParentElement(el)
            return p if p else None
        except Exception:
            return None


# ------------------------------------------------------------------------------ the engine
class BackgroundInput:
    """Stateful delivery engine (remembers which window the agent is working in for keystrokes)."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._last_hwnd = 0
        self._last_root = 0
        self._last_at = 0.0
        self._last_uia_point: tuple[int, int] | None = None  # set when the last click went through UIA
        self._drag_hwnd = 0

    # -- bookkeeping -----------------------------------------------------------------------
    def forget(self) -> None:
        with self._lock:
            self._last_hwnd = self._last_root = 0
            self._last_uia_point = None
            self._drag_hwnd = 0

    def _remember(self, hwnd: int, *, uia_point: tuple[int, int] | None = None) -> None:
        self._last_hwnd = hwnd
        self._last_root = _root(hwnd)
        self._last_at = time.monotonic()
        self._last_uia_point = uia_point

    @staticmethod
    def _target_at(px: int, py: int) -> int:
        hwnd = window_at(px, py)
        if not hwnd:
            raise BackgroundInputError(f"no window under screen point ({px}, {py})")
        return hwnd

    # -- dispatcher ------------------------------------------------------------------------
    def execute(self, cmd: Any, to_screen: Callable[[Any, Any], tuple[int, int]]) -> bool:
        """Deliver one parsed action; returns False for verbs this engine does not own."""
        verb = str(cmd.verb).lower()
        a = cmd.args
        with self._lock:
            if verb == "move":
                self.move(*to_screen(a["x"], a["y"]))
                return True
            if verb in ("click", "right_click", "double_click"):
                button = "right" if verb == "right_click" else str(a.get("button", "left")).lower()
                self.click(*to_screen(a["x"], a["y"]), button=button if button in BUTTONS else "left", double=verb == "double_click")
                return True
            if verb == "mouse_down":
                self.button_down(*to_screen(a["x"], a["y"]))
                return True
            if verb == "mouse_up":
                self.button_up(*to_screen(a["x"], a["y"]))
                return True
            if verb == "drag":
                x1, y1 = to_screen(a["x1"], a["y1"])
                x2, y2 = to_screen(a["x2"], a["y2"])
                steps = 14
                pts = [(x1 + (x2 - x1) * i / steps, y1 + (y2 - y1) * i / steps) for i in range(steps + 1)]
                self.drag_path(pts, step_delay=0.01)
                return True
            if verb in ("stroke", "circle", "ellipse"):
                pts = _shape_points(verb, a, to_screen)
                if len(pts) >= 2:
                    self.drag_path(pts, step_delay=0.006)
                return True
            if verb == "scroll":
                self.scroll(*to_screen(a["x"], a["y"]), dx=int(a.get("dx", 0)), dy=int(a.get("dy", 0)))
                return True
            if verb == "type":
                self.type_text(str(a.get("text", "")))
                return True
            if verb in ("press", "hotkey"):
                self.press([str(k) for k in a.get("keys", [])])
                return True
        return False

    # -- mouse -----------------------------------------------------------------------------
    def move(self, px: int, py: int) -> None:
        hwnd = self._target_at(px, py)
        if uses_uia(_class_name(hwnd)):
            return  # hover has no UI Automation equivalent; harmless no-op
        cx, cy, _, _ = to_window_coords(hwnd, px, py)
        _post(hwnd, WM_MOUSEMOVE, 0, _lp(cx, cy))

    def click(self, px: int, py: int, *, button: str = "left", double: bool = False) -> None:
        hwnd = self._target_at(px, py)
        self._remember(hwnd)
        if uses_uia(_class_name(hwnd)) and button == "left":
            fg_before = foreground_window()
            route = self._uia_click(px, py, hwnd)
            if route:
                if route not in ("value", "legacy"):  # only the control patterns can pull the window forward
                    _undo_focus_steal(fg_before, _root(hwnd))
                return
        cx, cy, sx, sy = to_window_coords(hwnd, px, py)
        hit = _send(hwnd, WM_NCHITTEST, 0, _lp(sx, sy))
        if hit not in (None, HTCLIENT, HTTRANSPARENT, HTNOWHERE, HTERROR):
            self._frame_click(hwnd, int(hit), button=button, double=double)
            return
        down, up, dblclk, mk = BUTTONS[button]
        lp = _lp(cx, cy)
        _post(hwnd, WM_MOUSEMOVE, 0, lp)
        _post(hwnd, down, mk, lp)
        time.sleep(0.02)
        _post(hwnd, up, 0, lp)
        if double:
            time.sleep(0.04)
            _post(hwnd, dblclk if (_class_style(hwnd) & CS_DBLCLKS) else down, mk, lp)
            time.sleep(0.02)
            _post(hwnd, up, 0, lp)

    @staticmethod
    def _frame_click(hwnd: int, hit: int, *, button: str, double: bool) -> None:
        """Clicks on caption buttons / title bar.  DefWindowProc's NC tracking loops wait for the
        real mouse, so map them to the equivalent WM_SYSCOMMAND instead."""
        root = _root(hwnd)
        if button == "left":
            if hit == HTCLOSE:
                _post(root, WM_SYSCOMMAND, SC_CLOSE, 0)
                return
            if hit == HTMINBUTTON:
                _post(root, WM_SYSCOMMAND, SC_MINIMIZE, 0)
                return
            if hit == HTMAXBUTTON or (hit == HTCAPTION and double):
                _post(root, WM_SYSCOMMAND, SC_RESTORE if _IsZoomed(root) else SC_MAXIMIZE, 0)
                return
            if hit == HTCAPTION:
                return  # a plain title-bar click would only activate the window: intentionally skipped
        raise BackgroundInputError(
            f"that point is on the window frame/menu bar (hit-test code {hit}); background mode cannot "
            "drive frame menus or resizing. Use the keyboard (e.g. alt+<letter>) or click inside the window"
        )

    def button_down(self, px: int, py: int) -> None:
        hwnd = self._target_at(px, py)
        self._remember(hwnd)
        self._drag_hwnd = hwnd
        cx, cy, _, _ = to_window_coords(hwnd, px, py)
        _post(hwnd, WM_MOUSEMOVE, 0, _lp(cx, cy))
        _post(hwnd, WM_LBUTTONDOWN, MK_LBUTTON, _lp(cx, cy))

    def button_up(self, px: int, py: int) -> None:
        hwnd = self._drag_hwnd if self._drag_hwnd and _IsWindow(self._drag_hwnd) else self._target_at(px, py)
        self._drag_hwnd = 0
        cx, cy, _, _ = to_window_coords(hwnd, px, py)
        _post(hwnd, WM_MOUSEMOVE, MK_LBUTTON, _lp(cx, cy))
        _post(hwnd, WM_LBUTTONUP, 0, _lp(cx, cy))

    def drag_path(self, pts: list[tuple[float, float]], *, step_delay: float = 0.01) -> None:
        x0, y0 = int(round(pts[0][0])), int(round(pts[0][1]))
        hwnd = self._target_at(x0, y0)
        if uses_uia(_class_name(hwnd)):
            raise BackgroundInputError(
                "dragging inside UWP/WinUI/WPF windows needs the real mouse; not available in background mode"
            )
        self._remember(hwnd)
        cx, cy, _, _ = to_window_coords(hwnd, x0, y0)
        last = _lp(cx, cy)
        _post(hwnd, WM_MOUSEMOVE, 0, last)
        _post(hwnd, WM_LBUTTONDOWN, MK_LBUTTON, last)
        try:
            time.sleep(0.015)
            for fx, fy in pts[1:]:
                cx, cy, _, _ = to_window_coords(hwnd, int(round(fx)), int(round(fy)))
                last = _lp(cx, cy)
                _post(hwnd, WM_MOUSEMOVE, MK_LBUTTON, last)
                time.sleep(step_delay)
        finally:
            _post(hwnd, WM_LBUTTONUP, 0, last)

    def scroll(self, px: int, py: int, *, dx: int = 0, dy: int = 0) -> None:
        hwnd = self._target_at(px, py)
        if uses_uia(_class_name(hwnd)):
            fg_before = foreground_window()
            if self._uia_scroll(px, py, dx, dy):
                _undo_focus_steal(fg_before, _root(hwnd), watch_s=0.15)
                return
            raise BackgroundInputError("no scrollable UI Automation element at that point of the UWP/WinUI window")
        cx, cy, sx, sy = to_window_coords(hwnd, px, py)
        _post(hwnd, WM_MOUSEMOVE, 0, _lp(cx, cy))
        for _ in range(min(abs(dy), 25)):
            _post(hwnd, WM_MOUSEWHEEL, _wheel_wparam(WHEEL_DELTA if dy > 0 else -WHEEL_DELTA), _lp(sx, sy))
        for _ in range(min(abs(dx), 25)):
            _post(hwnd, WM_MOUSEHWHEEL, _wheel_wparam(WHEEL_DELTA if dx > 0 else -WHEEL_DELTA), _lp(sx, sy))

    # -- keyboard --------------------------------------------------------------------------
    def _keyboard_target(self) -> tuple[int, int]:
        """(hwnd, root) that should receive keystrokes: focus window of the last clicked window."""
        root = self._last_root
        if root and (not _IsWindow(root) or time.monotonic() - self._last_at > KEYBOARD_TARGET_TTL_S):
            self.forget()
            root = 0
        if not root:
            fg = foreground_window()
            if fg and _pid(fg) != _OWN_PID:
                root = _root(fg)
                self._last_uia_point = None
        if not root:
            raise BackgroundInputError(
                "no target window for keyboard input yet: click the field you want to type into first"
            )
        self._last_root = root
        self._last_at = time.monotonic()
        gti = GUITHREADINFO()
        gti.cbSize = ctypes.sizeof(GUITHREADINFO)
        tid = _tid(root)
        if tid and _GetGUIThreadInfo(tid, ctypes.byref(gti)):
            focus = _h(gti.hwndFocus)
            if focus and _root(focus) == root:
                return focus, root
        last = self._last_hwnd
        if last and _IsWindow(last) and _root(last) == root:
            return last, root
        return root, root

    def type_text(self, text: str) -> None:
        if not text:
            return
        hwnd, _root_hwnd = self._keyboard_target()
        if self._last_uia_point is not None:
            fg_before = foreground_window()
            if self._uia_type(text):
                _undo_focus_steal(fg_before, _root_hwnd, watch_s=0.15)
                return
            raise BackgroundInputError(
                "the clicked UWP/WinUI element does not accept text via UI Automation "
                "(background keyboard input cannot reach UWP windows)"
            )
        sent = 0
        for ch in text:
            if ch == "\r":
                continue
            if ch == "\n":
                self._post_key(hwnd, VK_RETURN)
                continue
            if ch == "\t":
                self._post_key(hwnd, VK_TAB)
                continue
            data = ch.encode("utf-16-le")
            for i in range(0, len(data), 2):
                _post(hwnd, WM_CHAR, data[i] | (data[i + 1] << 8), 1)
            sent += 1
            if sent % 32 == 0:
                time.sleep(0.004)  # let the target drain its queue on long pastes

    @staticmethod
    def _post_key(hwnd: int, vk: int, *, alt: bool = False) -> None:
        sys_key = alt or vk in (VK_F10, VK_MENU)
        _post(hwnd, WM_SYSKEYDOWN if sys_key else WM_KEYDOWN, vk, _key_lparam(vk, up=False, alt=alt or vk == VK_MENU))
        _post(hwnd, WM_SYSKEYUP if sys_key else WM_KEYUP, vk, _key_lparam(vk, up=True, alt=alt))

    def press(self, keys: list[str]) -> None:
        from .windows_executor import resolve_windows_vk

        names = [k.strip() for k in keys if k and k.strip()]
        if not names:
            return
        combo = len(names) >= 2
        vks = [vk for vk in (resolve_windows_vk(k, in_combo=combo) for k in names) if vk is not None]
        if not vks:
            if len(names) == 1:
                self.type_text(names[0])
                return
            raise BackgroundInputError(f"unknown key names {names!r}")
        mods = [m for m in MODIFIER_ORDER if m in vks]
        main = [vk for vk in vks if vk not in MODIFIER_ORDER]
        if VK_LWIN in mods or VK_RWIN in mods:
            raise BackgroundInputError(
                "Windows-key shortcuts act on the shell and the user's foreground; background mode uses "
                "open_app / open_url instead (set SKYDIVE_INPUT_MODE=foreground for real key presses)"
            )
        if VK_MENU in mods and 0x09 in main:
            raise BackgroundInputError(
                "alt+tab would switch the user's foreground window; click the target window's visible content instead"
            )
        hwnd, root = self._keyboard_target()
        if self._last_uia_point is not None:
            raise BackgroundInputError(
                "background key presses cannot reach UWP/WinUI windows; use UI elements (buttons) instead"
            )
        if not mods:
            for vk in main:
                self._post_key(hwnd, vk)
            return
        if not main:  # bare modifier tap, e.g. "alt" to reveal menu accelerators
            for m in mods:
                self._post_key(hwnd, m, alt=m == VK_MENU)
            return
        if mods == [VK_MENU] and main == [VK_F4]:
            _post(root, WM_SYSCOMMAND, SC_CLOSE, 0)
            return
        if self._edit_command(hwnd, mods, main):
            return
        self._post_chord(hwnd, mods, main)

    @staticmethod
    def _edit_command(hwnd: int, mods: list[int], main: list[int]) -> bool:
        """Clipboard / select-all chords on standard Edit & RichEdit controls via their own messages."""
        if mods != [VK_CONTROL] or len(main) != 1:
            return False
        cls = _class_name(hwnd).lower()
        if not (cls == "edit" or cls.startswith("richedit") or ".edit." in cls):
            return False
        cmd = {
            ord("A"): (EM_SETSEL, 0, -1),
            ord("C"): (WM_COPY, 0, 0),
            ord("X"): (WM_CUT, 0, 0),
            ord("V"): (WM_PASTE, 0, 0),
            ord("Z"): (WM_UNDO, 0, 0),
        }.get(main[0])
        if cmd is None:
            return False
        _send(hwnd, cmd[0], cmd[1], cmd[2], timeout_ms=1000)
        return True

    @staticmethod
    def _post_chord(hwnd: int, mods: list[int], main: list[int]) -> None:
        """Post a modifier chord while the target thread's key state shows the modifiers held.

        AttachThreadInput shares our (non-UI) thread's key-state table with the target thread for a
        few milliseconds; the posted keys are then drained with WM_NULL round trips so the target has
        read them before the original state is restored.  No real key ever goes down, the user's own
        keyboard and the foreground window stay untouched.
        """
        alt_chord = VK_MENU in mods and VK_CONTROL not in mods
        down_msg = WM_SYSKEYDOWN if alt_chord else WM_KEYDOWN
        up_msg = WM_SYSKEYUP if alt_chord else WM_KEYUP
        tid = _tid(hwnd)
        me = int(_GetCurrentThreadId())
        attached = bool(tid and tid != me and _AttachThreadInput(me, tid, True))
        saved = (ctypes.c_ubyte * 256)()
        state_set = False
        posted = 0
        try:
            if attached and _GetKeyboardState(saved):
                chord = (ctypes.c_ubyte * 256).from_buffer_copy(saved)
                for m in mods:
                    chord[m] = (saved[m] & 0x01) | 0x80
                    side = _MODIFIER_SIDES.get(m)
                    if side is not None:
                        chord[side] = (saved[side] & 0x01) | 0x80
                state_set = bool(_SetKeyboardState(chord))
            for m in mods:
                _post(hwnd, down_msg, m, _key_lparam(m, up=False, alt=alt_chord))
                posted += 1
            for vk in main:
                _post(hwnd, down_msg, vk, _key_lparam(vk, up=False, alt=alt_chord))
                _post(hwnd, up_msg, vk, _key_lparam(vk, up=True, alt=alt_chord))
                posted += 2
            for m in reversed(mods):
                _post(hwnd, up_msg, m, _key_lparam(m, up=True, alt=alt_chord and m != VK_MENU))
                posted += 1
            if state_set:
                # Each completed WM_NULL round trip proves the target went back to its message loop,
                # i.e. dispatched at least one more of our posted messages.
                time.sleep(0.005)
                deadline = time.monotonic() + 0.6
                for _ in range(posted + 2 * len(main) + 2):
                    if time.monotonic() > deadline or _send(hwnd, WM_NULL, 0, 0, timeout_ms=250) is None:
                        break
                time.sleep(0.01)
        finally:
            if state_set:
                _SetKeyboardState(saved)
            if attached:
                _AttachThreadInput(me, tid, False)

    # -- UI Automation routes ----------------------------------------------------------------
    def _uia_click(self, px: int, py: int, hwnd: int) -> str | None:
        """Returns the route used ("value", "legacy", "invoke", "toggle", "select", "expand") or None."""
        uia, el = _Uia.element_at(px, py)
        if el is None:
            return None
        try:
            if int(el.CurrentProcessId) == _OWN_PID:
                return None
        except Exception:
            return None
        node = el
        for depth in range(3):
            if node is None:
                break
            route = self._uia_activate(node, depth)
            if route:
                self._remember(hwnd, uia_point=(px, py))
                return route
            node = _Uia.parent(uia, node)
        return None

    @staticmethod
    def _uia_activate(node: Any, depth: int) -> str | None:
        """Press one element through UI Automation.

        Order matters for background operation: ``LegacyIAccessible.DoDefaultAction`` presses UWP/XAML
        buttons *without* activating their window, whereas ``InvokePattern.Invoke`` called from a client
        makes UWP apps (e.g. Calculator) jump to the foreground and can register as user input
        (measured 2026-12-20).  Invoke/Toggle/Select/Expand remain as fallbacks; ``click`` undoes the
        focus steal they may cause.
        """
        if depth == 0:
            v = _Uia.pattern(node, _UIA_VALUE, "IUIAutomationValuePattern")
            if v is not None and not v.CurrentIsReadOnly:
                return "value"  # clicking a text box only focuses it; remembered for the next `type`
        p = _Uia.pattern(node, _UIA_LEGACY, "IUIAutomationLegacyIAccessiblePattern")
        if p is not None:
            try:
                if str(p.CurrentDefaultAction or "").strip():
                    p.DoDefaultAction()
                    return "legacy"
            except Exception:
                pass  # fall through to the UIA control patterns
        p = _Uia.pattern(node, _UIA_INVOKE, "IUIAutomationInvokePattern")
        if p is not None:
            p.Invoke()
            return "invoke"
        p = _Uia.pattern(node, _UIA_TOGGLE, "IUIAutomationTogglePattern")
        if p is not None:
            p.Toggle()
            return "toggle"
        p = _Uia.pattern(node, _UIA_SELITEM, "IUIAutomationSelectionItemPattern")
        if p is not None:
            p.Select()
            return "select"
        p = _Uia.pattern(node, _UIA_EXPAND, "IUIAutomationExpandCollapsePattern")
        if p is not None:
            if int(p.CurrentExpandCollapseState) == 0:
                p.Expand()
            else:
                p.Collapse()
            return "expand"
        return None

    def _uia_type(self, text: str) -> bool:
        if self._last_uia_point is None:
            return False
        _uia, el = _Uia.element_at(*self._last_uia_point)  # re-resolve: COM objects stay on their own thread
        if el is None:
            return False
        v = _Uia.pattern(el, _UIA_VALUE, "IUIAutomationValuePattern")
        if v is None or v.CurrentIsReadOnly:
            return False
        v.SetValue(str(v.CurrentValue or "") + text.replace("\r", ""))
        return True

    @staticmethod
    def _uia_scroll(px: int, py: int, dx: int, dy: int) -> bool:
        uia, node = _Uia.element_at(px, py)
        for _ in range(10):
            if node is None:
                return False
            sp = _Uia.pattern(node, _UIA_SCROLL, "IUIAutomationScrollPattern")
            if sp is not None:
                try:
                    for _ in range(min(abs(dy) * 3, 45)):
                        sp.Scroll(_SCROLL_NONE, _SCROLL_SMALL_DEC if dy > 0 else _SCROLL_SMALL_INC)
                    for _ in range(min(abs(dx) * 3, 45)):
                        sp.Scroll(_SCROLL_SMALL_INC if dx > 0 else _SCROLL_SMALL_DEC, _SCROLL_NONE)
                    return True
                except Exception:
                    pass  # not scrollable in that direction: try an ancestor
            node = _Uia.parent(uia, node)
        return False


def _shape_points(verb: str, a: dict[str, Any], to_screen: Callable[[Any, Any], tuple[int, int]]) -> list[tuple[float, float]]:
    """Same geometry as WindowsExecutor's stroke/circle/ellipse branch."""
    from .executor import _catmull_rom_smooth

    if verb == "stroke":
        raw = [to_screen(p[0], p[1]) for p in a.get("points", []) if len(p) >= 2]
        return _catmull_rom_smooth([(float(x), float(y)) for x, y in raw])
    cx, cy = to_screen(a["cx"], a["cy"])
    segs = max(16, min(64, int(a.get("segments", 36))))
    if verb == "circle":
        rx_pt, _ = to_screen(float(a["cx"]) + float(a["r"]), a["cy"])
        r = max(2.0, abs(float(rx_pt - cx)))
        return [(cx + r * math.cos(2 * math.pi * i / segs), cy + r * math.sin(2 * math.pi * i / segs)) for i in range(segs + 1)]
    rx_pt, _ = to_screen(float(a["cx"]) + float(a["rx"]), a["cy"])
    _, ry_pt = to_screen(a["cx"], float(a["cy"]) + float(a["ry"]))
    rx, ry = max(2.0, abs(float(rx_pt - cx))), max(2.0, abs(float(ry_pt - cy)))
    rad = math.radians(float(a.get("angle", 0.0)))
    ca, sa = math.cos(rad), math.sin(rad)
    pts: list[tuple[float, float]] = []
    for i in range(segs + 1):
        th = 2 * math.pi * i / segs
        lx, ly = rx * math.cos(th), ry * math.sin(th)
        pts.append((cx + lx * ca - ly * sa, cy + lx * sa + ly * ca))
    return pts


_ENGINE: BackgroundInput | None = None
_ENGINE_LOCK = threading.Lock()


def engine() -> BackgroundInput:
    global _ENGINE
    with _ENGINE_LOCK:
        if _ENGINE is None:
            _ENGINE = BackgroundInput()
        return _ENGINE


def execute(cmd: Any, to_screen: Callable[[Any, Any], tuple[int, int]]) -> bool:
    return engine().execute(cmd, to_screen)


def forget_keyboard_target() -> None:
    if _ENGINE is not None:
        _ENGINE.forget()
