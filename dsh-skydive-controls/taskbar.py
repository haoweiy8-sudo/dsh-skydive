"""Press buttons of the Windows 11 taskbar.

The taskbar is drawn by XAML above an old, invisible window. Mouse messages posted to a point there end in
that old window and do nothing, and its app buttons do not offer an accessibility press either. So an app
button is carried out for what it means: bring the app's window to the front, or start the app. The other
buttons (Start, search, tray) are pressed through UI Automation.
"""
import os
import re
import time

from guard import Activity
from taskbar_apps import FRIENDLY_NAMES, spoken_key

ROOTS = ('Shell_TrayWnd', 'Shell_SecondaryTrayWnd', 'TopLevelWindowForOverflowXamlIsland')
PANELS = ('Windows.UI.Core.CoreWindow', 'XamlExplorerHostIslandWindow', 'TopLevelWindowForOverflowXamlIsland', 'WindowsDashboard',
          'ControlCenterWindow', 'Shell_TrayWnd')
PANEL_PROGRAMS = ('startmenuexperiencehost.exe', 'searchhost.exe', 'searchapp.exe', 'shellexperiencehost.exe', 'shellhost.exe',
                  'explorer.exe', 'widgetboard.exe', 'widgets.exe')
APP = 'Appid:'
TRAY = ('SystemTrayIcon', 'NotifyItemIcon')
_COUNT = re.compile(r'\s+[-–—]\s+\d+\s.*$', re.S)
_PINNED = re.compile(r'\s*(?:已固定|已釘選|ピン留め済み|ピン留め|\bpinned)\s*$', re.I)


def app_name(name):
    """"微信 - 1 个运行窗口 已固定" -> "微信": what a person calls the button."""
    return _PINNED.sub('', _COUNT.sub('', str(name or ''))).strip() or str(name or '').strip()


def is_app(ident):
    return str(ident or '').startswith(APP)


def names(name):
    """Every usual spoken name of a taskbar app, in comparable form."""
    own, out = spoken_key(app_name(name)), set()
    for key, aliases in FRIENDLY_NAMES.items():
        group = {spoken_key(key), *map(spoken_key, aliases)}
        if own in group:
            out |= group
    return (out | {own}) - {''}


def called(label, name):
    return spoken_key(app_name(label)) in names(name)


def choose(windows, app_id, name, *, folder=lambda guid: ''):
    """Windows of one taskbar button, front to back. Each window is (hwnd, own id, process id string, exe path, class)."""
    wanted = app_id.casefold()
    path = re.sub(r'^\{[0-9a-f-]{36}\}', lambda m: folder(m[0]).replace('\\', r'\\') if folder(m[0]) else m[0], app_id, flags=re.I)
    path = path.casefold() if re.match(r'[a-z]:\\', path, re.I) else ''
    sure = [w[0] for w in windows if (w[1] or w[2]).casefold() == wanted or not w[1] and path and w[3].casefold() == path]
    if sure:
        return sure
    if wanted == 'microsoft.windows.explorer':
        return [w[0] for w in windows if w[4] in ('CabinetWClass', 'ExploreWClass')]
    known = names(name) | {spoken_key(app_id.split('.')[-1])}
    return [w[0] for w in windows if not w[1] and not w[2] and spoken_key(re.sub(r'\.exe$', '', os.path.basename(w[3]), flags=re.I)) in known]


class Taskbar:
    """The part that touches Windows."""

    def __init__(self, bg):
        self.bg = bg

    # -- which window belongs to a button ---------------------------------------------------
    def _window_id(self, hwnd):
        import ctypes
        from ctypes import wintypes
        from comtypes import COMMETHOD, GUID, HRESULT, IUnknown

        class Key(ctypes.Structure):
            _fields_ = [('fmtid', GUID), ('pid', wintypes.DWORD)]

        class Value(ctypes.Structure):
            _fields_ = [('vt', ctypes.c_ushort), ('reserved', ctypes.c_ushort * 3), ('text', ctypes.c_void_p), ('more', ctypes.c_void_p)]

        class Store(IUnknown):
            _iid_ = GUID('{886d8eeb-8cf2-4446-8d02-cdba1dbdcf99}')
            _methods_ = [COMMETHOD([], HRESULT, 'GetCount', (['out'], ctypes.POINTER(wintypes.DWORD), 'count')),
                         COMMETHOD([], HRESULT, 'GetAt', (['in'], wintypes.DWORD, 'index'), (['in'], ctypes.POINTER(Key), 'key')),
                         COMMETHOD([], HRESULT, 'GetValue', (['in'], ctypes.POINTER(Key), 'key'), (['in'], ctypes.POINTER(Value), 'value'))]
        store, value = ctypes.POINTER(Store)(), Value()
        if ctypes.windll.shell32.SHGetPropertyStoreForWindow(wintypes.HWND(hwnd), ctypes.byref(Store._iid_), ctypes.byref(store)):
            return ''
        store.GetValue(ctypes.byref(Key(GUID('{9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3}'), 5)), ctypes.byref(value))
        text = ctypes.wstring_at(value.text) if value.vt == 31 and value.text else ''
        ctypes.windll.ole32.PropVariantClear(ctypes.byref(value))
        return text

    def _process(self, hwnd):
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.windll.kernel32
        kernel.OpenProcess.restype = wintypes.HANDLE
        handle = kernel.OpenProcess(0x1000, False, self.bg._pid(hwnd))  # limited information only
        if not handle:
            return '', ''
        handle = wintypes.HANDLE(handle)
        try:
            size, text = wintypes.DWORD(1024), ctypes.create_unicode_buffer(1024)
            app = text.value if kernel.GetApplicationUserModelId(handle, ctypes.byref(size), text) == 0 else ''
            size, path = wintypes.DWORD(1024), ctypes.create_unicode_buffer(1024)
            kernel.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size))
            return app, path.value
        finally:
            kernel.CloseHandle(handle)

    @staticmethod
    def _folder(guid):
        import ctypes
        from comtypes import GUID
        out = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(GUID(guid)), 0, None, ctypes.byref(out)):
            return ''
        text = out.value or ''
        ctypes.windll.ole32.CoTaskMemFree(out)
        return text

    def _windows(self):
        """Windows that have a taskbar button, front to back."""
        import ctypes
        from ctypes import wintypes
        bg, user32, found = self.bg, ctypes.windll.user32, []

        def each(hwnd, _):
            hwnd = int(hwnd or 0)
            style = bg._exstyle(hwnd)
            shown = style & 0x40000 or not (style & 0x80 or user32.GetWindow(wintypes.HWND(hwnd), 4))  # app window, or no tool or owned one
            if user32.IsWindowVisible(wintypes.HWND(hwnd)) and shown and not bg._cloaked(hwnd) and bg._pid(hwnd) != bg._OWN_PID \
                    and bg._window_title(hwnd):
                found.append(hwnd)
            return True
        bg._EnumWindows(bg.WNDENUMPROC(each), 0)
        out = []
        for hwnd in found:
            try:
                own = self._window_id(hwnd)
            except Exception:
                own = ''
            out.append((hwnd, own, *self._process(hwnd), bg._class_name(hwnd)))
        return out

    def app_windows(self, app_id, name):
        return choose(self._windows(), app_id, name, folder=self._folder)

    def bars(self):
        """The taskbars, also while Windows hides them from the list of windows."""
        import ctypes
        from ctypes import wintypes
        find, out = ctypes.windll.user32.FindWindowExW, []
        find.restype = wintypes.HWND
        for name in ROOTS[:2]:
            hwnd = None
            while hwnd := find(None, wintypes.HWND(hwnd), name, None):
                out.append(int(hwnd))
        return out

    # -- acting ------------------------------------------------------------------------------
    def in_front(self, hwnd):
        """No ordinary window lies in front of it. The keyboard alone proves nothing: it can stay with a covered window."""
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        user32.GetLastActivePopup.restype = wintypes.HWND
        dialog = user32.GetLastActivePopup(wintypes.HWND(hwnd))
        for other in (w[0] for w in self._windows()):
            if user32.IsIconic(wintypes.HWND(other)):
                continue
            if other == hwnd:
                return True
            if other != dialog and not self.bg._exstyle(other) & 0x8:
                return False
        return False

    @staticmethod
    def _shown(hwnd):
        import ctypes
        from ctypes import wintypes
        return bool(ctypes.windll.user32.IsWindowVisible(wintypes.HWND(hwnd)))

    def panel_open(self):
        """Start, Search, task view or quick settings is showing and has the keyboard."""
        root = self.bg._root(self.bg.foreground_window() or 0)
        if not root or self.bg._class_name(root) not in PANELS[:-1]:
            return False
        exe = os.path.basename(self._process(root)[1]).casefold()
        # Quick settings can stay the front window after it closed; there is nothing left to close then.
        return exe in PANEL_PROGRAMS and self._shown(root)

    def leave_panel(self):
        """Close an open panel, which would keep the keyboard and cover the app. True when none is left."""
        from skydive_agent.actions import windows_executor
        for _ in range(4):  # Search first clears its text, and a panel that is still opening ignores the key
            if not self.panel_open():
                return True
            windows_executor._LAST_SYNTHETIC_ESC_AT = time.monotonic()  # not the user's Esc, which stops the task
            Activity.press_own_key(0x1B, 1)
            end = time.monotonic() + 0.5
            while self.panel_open() and time.monotonic() < end:
                time.sleep(0.05)
            time.sleep(0.1)
        return not self.panel_open()

    def raise_window(self, hwnd):
        """Show a window above the others. True when it is really there."""
        import ctypes
        from ctypes import wintypes
        bg, user32 = self.bg, ctypes.windll.user32
        user32.GetLastActivePopup.restype = wintypes.HWND
        handle = wintypes.HWND(hwnd)
        self.leave_panel()
        if user32.IsIconic(handle):
            user32.ShowWindowAsync(handle, 9)
            end = time.monotonic() + 1.5
            while user32.IsIconic(handle) and time.monotonic() < end:
                time.sleep(0.03)
        target = wintypes.HWND(user32.GetLastActivePopup(handle) or hwnd)  # an open dialog of it

        def settled(seconds):
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                if bg._root(bg.foreground_window() or 0) in (hwnd, target.value) and self.in_front(hwnd):
                    return True
                time.sleep(0.03)
            return False
        if not user32.SetForegroundWindow(target) or not settled(0.4):
            # Windows lets a program change the front window only after it had input. This key means nothing to any app.
            Activity.press_own_key(0xFC)
            user32.SetForegroundWindow(target)
            if not settled(0.6) and not self.in_front(hwnd) and not bg._exstyle(target.value) & 0x8:
                for place in (-1, -2):  # on top at least, without the keyboard
                    user32.SetWindowPos(target, wintypes.HWND(place), 0, 0, 0, 0, 0x4013)
                settled(0.4)
        # A panel lies above every window without being in their order, so ask for it separately.
        return not user32.IsIconic(handle) and self.in_front(hwnd) and not self.panel_open()

    def press(self, control, apps=None):
        """Carry out one taskbar button. Returns what happened, for the model; raises ValueError when nothing did."""
        if not is_app(control.ident):
            return self._system(control)
        app_id = control.ident[len(APP):].strip()
        found = self.app_windows(app_id, control.name)
        if found:
            title = lambda hwnd: self.bg._window_title(hwnd)[:60]
            target = found[0]
            if self.in_front(target):
                if len(found) == 1:
                    self.raise_window(target)  # the keyboard may still be elsewhere
                    return f'"{control.name[:40]}" was already in front'
                target = found[-1]  # the one not used for longest, so repeating goes through all of them
            if not self.raise_window(target):
                raise ValueError(f'"{control.name[:40]}" did not come to the front')
            more = '; other windows of it, click again for the next: ' + ', '.join(f'"{title(w)}"' for w in found if w != target)[:200] \
                if len(found) > 1 else ''
            return f'brought "{title(target)}" to the front{more}'
        self._start(app_id, control.name, apps)
        end = time.monotonic() + 6
        while time.monotonic() < end:
            time.sleep(0.25)
            found = self.app_windows(app_id, control.name)
            if found:
                time.sleep(0.4)
                if not self.in_front(found[0]):
                    self.raise_window(found[0])
                return f'started "{control.name[:40]}"; its window "{self.bg._window_title(found[0])[:60]}" is open'
        return f'asked Windows to start "{control.name[:40]}"; no window yet, wait for the next screenshot'

    def _start(self, app_id, name, apps):
        pinned = apps.resolve(name) if apps is not None else None
        if pinned is not None:
            apps.launch(pinned)
        else:
            os.startfile('shell:AppsFolder\\' + app_id)  # the same entry the button stands for

    def _system(self, control):
        uia, node = self.bg._Uia.element_at(control.x, control.y)
        for _ in range(3):
            if node is None:
                break
            if str(node.CurrentAutomationId or '') == control.ident:
                for number, interface, act in ((10015, 'IUIAutomationTogglePattern', 'Toggle'), (10000, 'IUIAutomationInvokePattern', 'Invoke')):
                    pattern = self.bg._Uia.pattern(node, number, interface)
                    if pattern is not None:
                        getattr(pattern, act)()
                        time.sleep(0.5)  # its panel slides in
                        return f'pressed "{control.name[:40]}"'
                break
            node = self.bg._Uia.parent(uia, node)
        raise ValueError(f'"{control.name[:40]}" cannot be pressed in the background')