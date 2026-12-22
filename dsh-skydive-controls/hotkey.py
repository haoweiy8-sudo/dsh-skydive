"""Small helper process: one system-wide shortcut that opens, stops or closes the Skydive bar.

Only standard-library ctypes is used. It prints one JSON line per event and exits when the
Host closes its input pipe. It never sees any other key: Windows reports just this shortcut.
"""
import ctypes
from ctypes import wintypes
import json
from pathlib import Path
import sys
import threading

WM_HOTKEY, WM_TIMER = 0x312, 0x113
NO_REPEAT = 0x4000
HOTKEY_ID = 0x5359


def emit(**event):
    print(json.dumps(event, ensure_ascii=True), flush=True)


class Shortcut:
    """Follow the shortcut in settings.json; a busy or invalid one is reported, never forced."""

    def __init__(self, register, unregister, read, report):
        self._register, self._unregister = register, unregister
        self._read, self._report = read, report
        self.current = None
        self._active = False

    def refresh(self):
        wanted = self._read()
        if wanted == self.current:
            return
        from settings import parse_hotkey
        if self._active:
            self._unregister()
            self._active = False
        self.current = wanted
        combo = parse_hotkey(wanted)
        if combo is None:
            self._report(event='off')
            return
        self._active = self._register(*combo)
        self._report(event='ready' if self._active else 'busy', hotkey=wanted)

    def close(self):
        if self._active:
            self._unregister()
            self._active = False


def main():
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from settings import load_settings
    user32 = ctypes.WinDLL('user32', use_last_error=True)
    user32.RegisterHotKey.argtypes = (wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT)
    user32.SetTimer.argtypes = (wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p)
    thread = ctypes.windll.kernel32.GetCurrentThreadId()

    def parent_gone():
        sys.stdin.buffer.read()  # returns only at end of file
        user32.PostThreadMessageW(thread, 0x12, 0, 0)  # WM_QUIT
    threading.Thread(target=parent_gone, daemon=True).start()

    shortcut = Shortcut(lambda mods, key: bool(user32.RegisterHotKey(None, HOTKEY_ID, mods | NO_REPEAT, key)),
                        lambda: user32.UnregisterHotKey(None, HOTKEY_ID),
                        lambda: load_settings().hotkey, emit)
    shortcut.refresh()
    user32.SetTimer(None, 0, 2000, None)  # notice a changed setting
    message = wintypes.MSG()
    while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
        if message.message == WM_HOTKEY and message.wParam == HOTKEY_ID:
            # Windows lets the process that received the shortcut pass the foreground on, so the
            # bar's text box can take the keyboard.
            user32.AllowSetForegroundWindow(-1)
            emit(event='toggle')
        elif message.message == WM_TIMER:
            shortcut.refresh()
    shortcut.close()


if __name__ == '__main__':
    main()
