"""Check what is really under a click, and choose how typed text reaches a window.

The model names every target it wants to press. Before anything is pressed, that name is compared with
the control UI Automation reports at the point. A different control is never pressed: the named one is
looked up in the same window instead, and if it is not there the model is told what it was aiming at.
Nothing here knows about a particular application.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import re
import shlex
import time
import unicodedata

from guard import caption_risk, element_at, facts_risk, Facts, _FIND, _TRASH, _WEB
import taskbar

CLICKS = ('click', 'double_click', 'right_click')
MAX_KEYS = 64
# Button, CheckBox, ComboBox, Hyperlink, ListItem, MenuItem, RadioButton, TabItem, TreeItem, SplitButton
PRESSABLE = (50000, 50002, 50003, 50005, 50007, 50011, 50013, 50019, 50024, 50031)
EDIT, TEXT, DOCUMENT, WINDOW, PANE = 50004, 50020, 50030, 50032, 50033
SLIDER, SPINNER, COMBO, THUMB = 50015, 50016, 50003, 50027

# What accessibility APIs call a printed symbol. Whole names only, so "メモリ加算" is not "+".
_ALIASES = (
    ('+', 'plus', 'add', 'addition', '加', '加号', '加號', '加法', 'プラス', '加算', '足す'),
    ('-', '−', '–', 'minus', 'subtract', 'subtraction', '减', '减号', '減', '減號', '减法', 'マイナス', '減算', '引く'),
    ('*', '×', '✕', 'x', 'multiply', 'multiply by', 'multiplication', 'times', '乘', '乘以', '乘号', '乘號', '乘法', '乗算', '掛ける'),
    ('/', '÷', 'divide', 'divide by', 'division', '除', '除以', '除号', '除號', '除法', '除算', '割る'),
    ('=', 'equals', 'equal', 'equal sign', '等于', '等於', '等号', '等號', 'イコール'),
    ('.', 'decimal separator', 'decimal point', 'point', 'dot', '小数点', '小數點', '小数点分隔符', '小數點分隔符號'),
    ('%', 'percent', '百分比', '百分号', 'パーセント'),
    ('(', 'left parenthesis', 'open parenthesis', '左括号', '左括弧', '左かっこ'),
    (')', 'right parenthesis', 'close parenthesis', '右括号', '右括弧', '右かっこ'),
    ('⌫', 'backspace', '退格', 'バックスペース'),
    ('ce', 'clear entry', '清除输入', '清除輸入', '入力のクリア'),
    ('c', 'clear', '清除', 'クリア'),
    *((str(n), en, zh) for n, (en, zh) in enumerate(zip(
        ('zero', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine'), '零一二三四五六七八九'))),
)
_CANON = {name: names[0] for names in _ALIASES for name in names}
_OPPOSITE = re.compile(r"不|取消|撤销|非|^未|しない|解除|\b(?:not|no|cancel|undo|un\w+|don.?t|never)\b", re.I)


class TargetError(ValueError):
    """The action was not delivered; the message tells the model what is really there."""

    def __init__(self, message, *, unnamed=0):
        super().__init__(message)
        self.unnamed = unnamed  # window whose control has no readable name; the same click may be repeated once told


@dataclass(frozen=True)
class Control:
    name: str = ''
    ident: str = ''
    kind: int = 0
    x: int = 0
    y: int = 0

    @property
    def edit(self):
        return self.kind == EDIT


def norm(text):
    text = unicodedata.normalize('NFKC', str(text or '')).casefold().split('\t')[0]
    text = re.sub(r'\s*\((?:&?[a-z0-9])\)', '', text) if len(text) > 3 else text  # access key: 发送(S)
    text = re.sub(r'\s+', ' ', text).strip()
    return text.rstrip(' .…:：。') or text


def _key(text):
    text = re.sub(r'(?<=.)\s*(?:\b(?:button|key)|按钮|按鈕|按键|键|ボタン|キー)$', '', norm(text))
    return _CANON.get(text, text)


def _words(ident):
    """equalButton -> "equal": a developer's identifier is often the English name of a localized control."""
    words = re.sub(r'(?<=[a-z0-9])(?=[A-Z])|[_\-.]+', ' ', str(ident or ''))
    return re.sub(r'\s*\b(?:button|btn)\b\s*', '', words, flags=re.I).strip()


def same(label, control):
    """The label is this control's whole name, its usual symbol, or its identifier."""
    if taskbar.is_app(control.ident):
        return taskbar.called(label, control.name)
    wanted = _key(label)
    if control.ident in taskbar.TRAY and len(wanted) > 1 and norm(control.name).startswith(wanted + ' '):
        return True  # "音量" for "音量 扬声器: 18%"
    ident = _key(_words(control.ident))
    return bool(wanted) and (wanted == _key(control.name) or len(ident) > 0 and wanted == ident)


def similar(label, control):
    """The label is part of the name ("提交订单" for "提交订单 ¥25") and does not turn it into its opposite."""
    wanted, actual = norm(label), norm(control.name)
    if min(len(wanted), len(actual)) < 2 or bool(_OPPOSITE.search(wanted)) != bool(_OPPOSITE.search(actual)):
        return False
    short, long = sorted((wanted, actual), key=len)
    if re.search(r'[a-z0-9]', short):
        return re.search(rf'(?<![a-z0-9]){re.escape(short)}(?![a-z0-9])', long) is not None
    return long.startswith(short) or re.search(rf'(?:^|[\s,，、|/]){re.escape(short)}(?:$|[\s,，、|/])', long) is not None


def click_label(cmd):
    """The target name the model wrote after the coordinates, or ''."""
    for field in ('label', 'name', 'target'):
        if isinstance(cmd.args.get(field), str):
            return cmd.args[field].strip()
    raw = str(cmd.raw or '').strip()
    for a, b in (('“', '"'), ('”', '"')):
        raw = raw.replace(a, b)
    try:
        rest = shlex.split(raw, comments=False)[3:]
    except ValueError:
        return ''
    rest = [part for i, part in enumerate(rest) if i or part.lower() not in ('left', 'right', 'middle')]
    label = ' '.join(rest).split(' # ')[0].strip()
    return '' if label.startswith('#') else label


_INTO = re.compile(r'^type\s+"((?:[^"\\]|\\.)*)"\s+(?:in|into)\s+"([^"]+)"\s*$', re.I | re.S)


def typed(cmd):
    """(text, window or field name) of a type command."""
    into = cmd.args.get('into')
    if isinstance(into, str):
        return str(cmd.args.get('text') or ''), into.strip()
    raw = str(cmd.raw or '').strip()
    for a, b in (('“', '"'), ('”', '"')):
        raw = raw.replace(a, b)
    match = _INTO.match(raw)
    if match:
        text = re.sub(r'\\(.)', lambda m: {'n': '\n', 't': '\t'}.get(m[1], m[1]), match[1])
        return text, match[2].strip()
    return str(cmd.args.get('text') or ''), ''


class Screen:
    """The only part that touches Windows; tests replace it."""

    def __init__(self):
        from skydive_agent.actions import background_input as bg
        self.bg = bg
        self.field = None  # (window, x, y) of the text field selected last
        self.taskbar = taskbar.Taskbar(bg)

    def is_taskbar(self, root):
        return self.bg._class_name(root) in taskbar.ROOTS

    def press_taskbar(self, control, apps=None):
        return self.taskbar.press(control, apps)

    def ready(self):
        return self.bg._Uia.client() is not None

    def at(self, x, y):
        """Pressable control (or text field) at a physical point; empty name when there is none."""
        uia, element = element_at(x, y)
        first = ''
        try:
            if element is None or int(element.CurrentProcessId) == self.bg._OWN_PID:
                return Control(x=x, y=y)
            for _ in range(4):
                if element is None:
                    break
                name, kind = str(element.CurrentName or '').strip(), int(element.CurrentControlType)
                ident = str(element.CurrentAutomationId or '')
                if kind in PRESSABLE:
                    if taskbar.is_app(ident):
                        name = taskbar.app_name(name)
                    return Control(name or first or self._other_name(uia, element), ident, kind, x, y)
                if kind == EDIT or (kind == DOCUMENT and self._editable(element)):
                    return Control(name if kind == EDIT else '', ident, EDIT, x, y)
                if kind in (SLIDER, SPINNER):
                    return Control(name or first, ident, kind, x, y)
                if kind in (DOCUMENT, WINDOW, PANE):
                    break
                first = first or name
                element = self.bg._Uia.parent(uia, element)
        except Exception:
            pass
        return Control(first, '', TEXT if first else 0, x, y)

    def _other_name(self, uia, element):
        """A tooltip or the text of a child, for icon buttons without a name of their own."""
        try:
            tip = str(element.CurrentHelpText or '').strip()
            if tip:
                return tip
            found = element.FindAll(4, uia.CreateTrueCondition())
            return next((name for i in range(min(found.Length, 12))
                         if (name := str(found.GetElement(i).CurrentName or '').strip())), '')
        except Exception:
            return ''

    def _editable(self, element):
        """Rich edit controls call themselves documents; so do web pages, which are not fields."""
        try:
            if 'edit' in str(element.CurrentClassName or '').lower():
                return True
            value = self.bg._Uia.pattern(element, 10002, 'IUIAutomationValuePattern')
            return value is not None and not value.CurrentIsReadOnly
        except Exception:
            return False

    def layout(self):
        """The windows of the screenshot that is being taken, front to back."""
        import ctypes
        bg, out = self.bg, []

        def each(hwnd, _):
            hwnd, box = int(hwnd or 0), bg._RECT()
            if not bg._skip_toplevel(hwnd) and bg._GetWindowRect(hwnd, ctypes.byref(box)) and box.right > box.left and box.bottom > box.top:
                out.append((hwnd, (box.left, box.top, box.right, box.bottom)))
            return True
        bg._EnumWindows(bg.WNDENUMPROC(each), 0)
        # While Start or Search is open Windows leaves the taskbar, and that panel itself, out of its list.
        box = bg._RECT()
        for hwnd in (*self.taskbar.bars(), bg._root(bg.foreground_window() or 0)):
            if hwnd and hwnd not in dict(out) and not bg._skip_toplevel(hwnd) and bg._GetWindowRect(hwnd, ctypes.byref(box)):
                out.insert(0, (hwnd, (box.left, box.top, box.right, box.bottom)))
        return out

    def blocked(self, root):
        """Title of the dialog that keeps this window from taking input, or None."""
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        if not root or user32.IsWindowEnabled(wintypes.HWND(root)):
            return None
        user32.GetWindow.restype, user32.GetWindow.argtypes = wintypes.HWND, (wintypes.HWND, wintypes.UINT)
        popup = int(user32.GetWindow(root, 6) or 0)  # GW_ENABLEDPOPUP
        return self.bg._window_title(popup) if popup and popup != root else ''

    def is_password(self):
        """The field that would receive the text hides what is typed."""
        try:
            engine = self.bg.engine()
            focus, root = engine._keyboard_target()
            if 'edit' in self.bg._class_name(focus).lower():
                import ctypes
                from ctypes import wintypes
                style = ctypes.windll.user32.GetWindowLongW(wintypes.HWND(focus), -16)
                return bool(style & 0x20) and self.bg._class_name(focus).lower() == 'edit'
            if self.field and self.field[0] == root:
                _, element = self.bg._Uia.element_at(*self.field[1:])
                return element is not None and bool(element.CurrentIsPassword)
        except Exception:
            pass
        return False

    def scroll_state(self, x, y):
        """(vertical, horizontal) position in percent of the area that scrolls here, or None."""
        uia, element = self.bg._Uia.element_at(x, y)
        for _ in range(12):
            if element is None:
                return None
            pattern = self.bg._Uia.pattern(element, 10004, 'IUIAutomationScrollPattern')
            try:
                if pattern is not None and (pattern.CurrentVerticallyScrollable or pattern.CurrentHorizontallyScrollable):
                    return round(pattern.CurrentVerticalScrollPercent), round(pattern.CurrentHorizontalScrollPercent)
            except Exception:
                return None
            element = self.bg._Uia.parent(uia, element)
        return None

    def slider_value(self, x, y):
        uia, element = self.bg._Uia.element_at(x, y)
        for _ in range(3):
            if element is None:
                return None
            pattern = self.bg._Uia.pattern(element, 10003, 'IUIAutomationRangeValuePattern')
            if pattern is not None:
                return pattern.CurrentValue
            element = self.bg._Uia.parent(uia, element)
        return None

    def root_at(self, x, y):
        hwnd = self.bg.window_at(x, y)
        return self.bg._root(hwnd) if hwnd else 0

    def _find(self, root, kinds):
        uia = self.bg._Uia.client()
        if uia is None or not root:
            return []
        try:
            wanted = None
            for kind in kinds:
                one = uia.CreatePropertyCondition(30003, kind)
                wanted = one if wanted is None else uia.CreateOrCondition(wanted, one)
            cache = uia.CreateCacheRequest()
            for prop in (30001, 30003, 30005, 30010, 30011, 30022):
                cache.AddProperty(prop)
            found = uia.ElementFromHandle(root).FindAllBuildCache(4, wanted, cache)
            out = []
            for i in range(min(found.Length, 4000)):
                item = found.GetElement(i)
                box = item.CachedBoundingRectangle
                if item.CachedIsEnabled and not item.CachedIsOffscreen and box.right > box.left and box.bottom > box.top:
                    name, ident = str(item.CachedName or '').strip(), str(item.CachedAutomationId or '')
                    out.append(Control(taskbar.app_name(name) if taskbar.is_app(ident) else name, ident,
                                       int(item.CachedControlType), (box.left + box.right) // 2, (box.top + box.bottom) // 2))
            return out
        except Exception:
            return []

    def controls(self, root):
        return self._find(root, (*PRESSABLE, EDIT, SLIDER))

    def pieces(self, root):
        """Controls and plain text, for things to drag."""
        return self._find(root, (*PRESSABLE, EDIT, SLIDER, TEXT, 50006, 50026, 50029))

    def texts(self, root):
        """Short text shown in a window, to report what a sequence of presses led to."""
        return [item.name for item in self._find(root, (TEXT,)) if item.name and len(item.name) <= 80]

    def windows(self):
        """Visible windows of other programs, front to back: (root, title)."""
        bg, out = self.bg, []

        def each(hwnd, _):
            hwnd = int(hwnd or 0)
            title = '' if bg._skip_toplevel(hwnd) else bg._window_title(hwnd)
            if title:
                out.append((hwnd, title))
            return True
        bg._EnumWindows(bg.WNDENUMPROC(each), 0)
        return out

    def keyboard(self):
        """Window that this task last worked in, or 0."""
        engine = self.bg.engine()
        fresh = time.monotonic() - engine._last_at < self.bg.KEYBOARD_TARGET_TTL_S
        return engine._last_root if fresh and engine._last_root and self.bg._IsWindow(engine._last_root) else 0

    def visible(self):
        """Titles whose title bar is really on the main screen, so naming them tells the model nothing new."""
        import ctypes
        box, titles = self.bg._RECT(), []
        width, height = (ctypes.windll.user32.GetSystemMetrics(i) for i in (0, 1))
        for root, title in self.windows():
            if self.bg._GetWindowRect(root, ctypes.byref(box)):
                x, y = (box.left + box.right) // 2, box.top + 14
                if 0 <= x < width and 0 <= y < height and self.root_at(x, y) == root:
                    titles.append(title)
        return titles[:4]

    def front(self):
        hwnd = self.bg.foreground_window()
        return self.bg._root(hwnd) if hwnd and self.bg._pid(hwnd) != self.bg._OWN_PID else 0

    def work_in(self, root):
        engine = self.bg.engine()
        if engine._last_root != root:
            engine._remember(root)
        engine._last_at = time.monotonic()  # an expired target would fall back to whatever window is in front

    def field_selected(self, root):
        """Whether the last click in this window put the cursor in a field that takes text."""
        engine = self.bg.engine()
        return engine._last_root == root and engine._last_uia_point is not None \
            and self.at(*engine._last_uia_point).edit

    def field_text(self):
        """Content of the field that receives typing, or None when it cannot be read."""
        engine = self.bg.engine()
        point = engine._last_uia_point
        if point is None:
            focus, root = engine._keyboard_target()
            if 'edit' in self.bg._class_name(focus).lower():
                import ctypes
                from ctypes import wintypes
                send = ctypes.windll.user32.SendMessageTimeoutW
                buffer, done = ctypes.create_unicode_buffer(60001), ctypes.c_size_t()
                send.argtypes = (wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_void_p, wintypes.UINT,
                                 wintypes.UINT, ctypes.POINTER(ctypes.c_size_t))
                return buffer.value if send(focus, 0x000D, 60000, buffer, 2, 500, ctypes.byref(done)) else None  # WM_GETTEXT
            if not self.field or self.field[0] != root:
                return None
            point = self.field[1:]
        _, element = self.bg._Uia.element_at(*point)
        if element is None or element.CurrentIsPassword:
            return None
        pattern = None if element is None else self.bg._Uia.pattern(element, 10002, 'IUIAutomationValuePattern')
        try:
            return None if pattern is None else str(pattern.CurrentValue or '')
        except Exception:
            return None

    def is_files(self, root):
        return self.bg._class_name(root).lower() in ('cabinetwclass', 'explorewclass', 'progman', 'workerw')

    def is_web(self, root):
        return self.bg._class_name(root).lower() in _WEB

    def in_field(self, root):
        return self.field is not None and self.field[0] == root

    def needs_controls(self, root):
        """True for windows that ignore posted key presses (UWP and WinUI)."""
        name = self.bg._class_name(root)
        return self.bg.uses_uia(name) and not name.startswith('HwndWrapper')


def drag_labels(cmd):
    """(source, destination) named after the coordinates of a drag."""
    args = cmd.args
    if args.get('source') or args.get('target'):
        return str(args.get('source') or '').strip(), str(args.get('target') or '').strip()
    names = re.findall(r'"((?:[^"\\]|\\.)*)"', str(cmd.raw or '').replace('“', '"').replace('”', '"'))
    return (names + ['', ''])[0].strip(), (names + ['', ''])[1].strip()


def _heads(title, x, y, pieces):
    """An empty spot belongs to the area under this title: no other text or control is nearer to it."""
    def far(item):
        return (item.x - x) ** 2 + (item.y - y) ** 2
    return title.y <= y and not any(item.name and norm(item.name) != norm(title.name) and far(item) <= far(title) for item in pieces)


def _drag_end(screen, root, label, x, y, what):
    here = screen.at(x, y)
    if here.name and here.kind and (here.kind != TEXT or label):
        if not label:
            raise TargetError(f'Not dragged: the {what} is "{here.name[:60]}" but was not named. Repeat as '
                              'drag X1 Y1 X2 Y2 "source" to "target"')
        if same(label, here) or similar(label, here):
            return here
    if label:
        pieces = screen.pieces(root)
        found = [item for item in _unique(label, pieces) if screen.root_at(item.x, item.y) == root]
        spots = {(item.x // 12, item.y // 12): item for item in found}
        if len(spots) == 1:
            only = next(iter(spots.values()))
            if what == 'target' and not here.name and only.kind == TEXT and _heads(only, x, y, pieces):
                return replace(only, x=x, y=y)  # the free space of an area, not its title
            return only
        if here.name or len(spots) > 1:
            raise TargetError(f'Not dragged: the {what} at that point is "{here.name[:60] or "unnamed"}", not "{label[:60]}", and '
                              f'{len(spots)} things here have that name. Look again')
    return here


@dataclass(frozen=True)
class DragPlan:
    start: Control
    end: Control
    root: int
    known: bool
    risk: tuple | None


def plan_drag(screen, cmd, start, end, layout=None):
    """Check both ends of a drag. `risk` is set when letting go there may move or delete something."""
    root = same_place(screen, layout, *start)
    if same_place(screen, layout, *end) != root:
        raise TargetError('Not dragged: dragging from one window to another is not possible in the background. '
                          'Use cut and paste, or a menu')
    if screen.is_taskbar(root):
        raise TargetError('Not dragged: the taskbar cannot be dragged on in the background')
    source, target = drag_labels(cmd)
    a, b = _drag_end(screen, root, source, *start, 'source'), _drag_end(screen, root, target, *end, 'target')
    if a.kind == SLIDER:
        b = Control(kind=b.kind, x=end[0], y=end[1])  # the end of a slider drag is a position, not a thing
    names = [text for text in (a.name, source, b.name, target) if text]
    risk = next((found for name in names if (found := facts_risk(Facts((name,))))), None)
    if risk is None and any(_TRASH.search(name) for name in names):
        risk = 'delete', f'{a.name or source} → {b.name or target}'
    if risk is None and screen.is_files(root):
        risk = 'move', f'{a.name or source} → {b.name or target or "文件夹"}'
    return DragPlan(a, b, root, bool(a.kind and a.name), risk)


def notches(pixels):
    """Wheel steps for a distance in pixels; one step is about 100 pixels."""
    return 0 if not pixels else max(1, min(15, round(abs(pixels) / 100))) * (1 if pixels > 0 else -1)


def _unique(label, controls):
    """The one control with this name, counting the same control reported twice once."""
    hits = {(item.x, item.y): item for item in controls if same(label, item)}
    return list(hits.values())


def _covers(screen, root, item):
    """The control's centre is really on top, not under another window or panel."""
    seen = screen.at(item.x, item.y)
    return screen.root_at(item.x, item.y) == root and (not seen.name or same(item.name, seen) or norm(seen.name) == norm(item.name))


@dataclass(frozen=True)
class Aim:
    control: Control
    root: int
    moved: bool = False
    checked: bool = True


def mouse_spot():
    """Where the user's own mouse is; background actions never move it."""
    import ctypes
    from ctypes import wintypes
    spot = wintypes.POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(spot))
    return spot.x, spot.y


def _above(layout, root, x, y):
    """Windows whose rectangle covers a point in front of `root`, whether or not they are solid there."""
    out = set()
    for other, box in layout:
        if other == root:
            break
        if box[0] <= x < box[2] and box[1] <= y < box[3]:
            out.add(other)
    return out


def same_place(screen, layout, x, y):
    """Raise TargetError when another window is at this point now than in the screenshot. Returns the window."""
    root = screen.root_at(x, y)
    if layout:
        now, then = screen.layout(), dict(layout)
        # A window can be see-through and let clicks pass (widgets, overlays). It is no obstacle now if it
        # lay there in the screenshot too; one that was in front then and is gone may have hidden the target.
        if root not in then or _above(layout, root, x, y) - _above(now, root, x, y):
            raise TargetError('Not done: another window is at that point now than in the screenshot (moved, covered, or a new '
                              'window opened). Look at the new screenshot')
        if dict(now).get(root) != then[root]:
            raise TargetError('Not done: that window has moved since the screenshot. Look at the new screenshot')
    free = screen.blocked(root)
    if free is not None:
        raise TargetError(f'Not done: a dialog is waiting for an answer first{f": {free[:60]!r}" if free else ""}')
    return root


def aim(screen, label, x, y, *, blind=()):
    """Return the control to press for `label` at a physical point, or raise TargetError.

    `blind` holds the windows for which the model has been told that a control there cannot be checked.
    """
    root, here = screen.root_at(x, y), screen.at(x, y)
    if not label:
        if here.edit:
            return Aim(here, root)
        if not here.name:
            if root in blind:
                return Aim(here, root, checked=False)
            raise TargetError('Not clicked: the target was not named and the control there has no readable name. '
                              'Repeat it as click X Y "visible label"', unnamed=root)
        raise TargetError(f'Not clicked: that point is "{here.name[:60]}". If you want it, repeat with its name: '
                          f'click X Y "{here.name[:60]}"')
    if same(label, here):
        return Aim(here, root)
    controls = screen.controls(root)
    found = [item for item in _unique(label, controls) if _covers(screen, root, item)]
    if len(found) == 1:
        return Aim(replace(found[0], name=found[0].name or label), root, moved=True)
    if len(found) > 1:
        raise TargetError(f'Not clicked: that point is "{here.name[:60] or "unnamed"}", and {len(found)} controls here are '
                          f'named "{label[:60]}". Aim at the centre of the one you mean')
    if here.name and similar(label, here):
        return Aim(here, root)
    if here.edit and not here.name:
        return Aim(here, root)  # a field without a name: selecting it presses nothing
    if not here.name:
        if root in blind:
            return Aim(here, root, checked=False)
        raise TargetError(f'Not clicked: no control named "{label[:60]}" was found and the one at that point has no readable '
                          'name. Check the screenshot; if the point is right, repeat the same click alone', unnamed=root)
    raise TargetError(f'Not clicked: that point is "{here.name[:60]}", not "{label[:60]}", and no control with that name was '
                      f'found. Look again; if "{here.name[:60]}" is the one you want, repeat with exactly that name')


@dataclass(frozen=True)
class Typing:
    text: str
    root: int
    keys: tuple = ()      # on-screen keys to press instead of posting characters
    field: Control | None = None  # a named field to select first


def _window(screen, name):
    wanted, windows = norm(name), screen.windows()
    exact = [root for root, title in windows if norm(title) == wanted]
    if exact:
        return exact[0]
    if len(wanted) < 2:
        return 0
    near = [root for root, title in windows if wanted in norm(title)]
    if len(near) > 1:
        raise TargetError(f'Not typed: several windows match "{name[:60]}". Use the full window title')
    return near[0] if near else 0


def _titles(screen):
    seen = ', '.join(f'"{title[:60]}"' for title in screen.visible())
    return f'. Windows on the screen: {seen}' if seen else ''


def plan_typing(screen, text, into='', *, opened=False):
    """Choose the window and the way to deliver `text`; raises TargetError when it would go astray."""
    field = None
    if into:
        root = _window(screen, into)
        if not root:
            base = screen.keyboard() or (screen.front() if opened else 0)
            shown_now = screen.visible()
            places = [base] if base else [r for r, title in screen.windows() if title in shown_now][:4]
            found = [(r, item) for r in places for item in _unique(into, screen.controls(r)) if item.edit]
            if len(found) != 1:
                raise TargetError(f'Not typed: no single window or text field is named "{into[:60]}". Use the title exactly as '
                                  'shown in its title bar, or click the field first' + _titles(screen))
            root, field = found[0]
    else:
        root = screen.keyboard() or (screen.front() if opened else 0)
        if not root:
            raise TargetError('Not typed: it is not clear which window should receive this. '
                              'Use: type "text" into "window title"' + _titles(screen))
    if not text:
        raise TargetError('Not typed: the text is empty')
    if field is None and screen.is_web(root) and not screen.in_field(root):
        # Letters that reach a page outside its fields are shortcuts there ("e" archives, "#" deletes).
        fields = text_fields(screen, root)
        if len(fields) != 1:
            named = ', '.join(f'"{item.name[:40]}"' for item in fields if item.name)
            raise TargetError('Not typed: no text field of this window is selected. Click the field first'
                              + (f', or use its name: type "text" into one of {named}' if named else ''))
        field = fields[0]
    if field is not None or not screen.needs_controls(root) or screen.field_selected(root):
        return Typing(text, root, field=field)
    return Typing(text, root, keys=on_screen_keys(text, screen.controls(root)))


def on_screen_keys(text, controls):
    """The visible keys that enter `text` in a window that accepts no typing, e.g. a keypad."""
    text = re.sub(r'(?<=\d),(?=\d{3}(?!\d))', '', unicodedata.normalize('NFKC', text).replace('\r', ''))
    symbols = [ch for ch in text if ch != ' ']
    if not is_keypad(controls):
        symbols = []  # not a keypad: a lone "1" may be a page number or a tab
    if symbols and symbols[-1] == '\n':  # Enter confirms, which "=" may already have done
        symbols = symbols[:-1] + ([] if symbols[:-1] and _key(symbols[-2]) == '=' else ['='])
    if not symbols or len(symbols) > MAX_KEYS:
        raise TargetError('Not typed: this window takes no background typing here. Click its text field first')
    keys = []
    for symbol in symbols:
        found = [item for item in _unique(symbol, controls) if item.kind in PRESSABLE and not caption_risk(item.name)
                 and (not symbol.isalpha() or norm(item.name) == norm(symbol))]  # "c" is a letter here, not Clear
        if len(found) != 1:
            raise TargetError(f'Not typed: this window takes no background typing here and has no single key for '
                              f'{symbol!r}. Click its text field first, or click its controls by name')
        keys.append(found[0])
    return tuple(keys)


def plan_press(screen, keys, *, opened=False):
    """Window for a key press, or the on-screen key that stands for it; raises TargetError."""
    root = screen.keyboard() or (screen.front() if opened else 0)
    if not root:
        raise TargetError('Not pressed: it is not clear which window should receive this. Click its text field first')
    if not screen.needs_controls(root):
        return Typing('', root)
    single = {'enter': '\n', 'return': '\n', 'plus': '+', 'minus': '-'}.get(keys[0], keys[0]) if len(keys) == 1 else ''
    if len(single) == 1 and not screen.field_selected(root):
        return Typing(single, root, keys=on_screen_keys(single, screen.controls(root)))
    raise TargetError('Not pressed: this window takes no background key presses. Click its controls by name instead')


def is_keypad(controls):
    return sum(len(norm(item.name)) == 1 for item in controls) >= 10


def text_fields(screen, root):
    """Visible fields of a window, without the address and search boxes of the program itself."""
    return [item for item in screen.controls(root) if item.edit and not _FIND.search(item.name)]


def typing_facts(screen):
    """One line for the model: which visible windows and fields take a whole line of text at once."""
    front, parts = screen.visible(), []
    for root, title in screen.windows():
        if title not in front or len(parts) >= 4:
            continue
        keypad = screen.needs_controls(root) and is_keypad(screen.controls(root))
        fields = [f'"{item.name[:40]}"' for item in text_fields(screen, root) if item.name][:4] if screen.is_web(root) else []
        parts.append(f'"{title[:60]}"' + (f' (its text fields: {", ".join(fields)}; use the field name as the window title)' if fields else ''
                                          ) + (' (its on-screen keys count as a keyboard: send the whole expression in ONE `type` '
                                          'line, do not click the keys)' if keypad else ''))
    return 'Windows on the screen that `type "text" into "window title"` can reach: ' + '; '.join(parts) if parts else ''


def shown(screen, root):
    """One line with the text a window shows now."""
    seen = list(dict.fromkeys(re.sub(r'\s+', ' ', text) for text in screen.texts(root)))
    return ' | '.join(seen)[:200]


def model_point(point, x, y):
    """Screenshot coordinates of a physical point; `point` maps the other way and is linear."""
    (ax, ay), (bx, by) = point(100, 100), point(500, 500)
    return (round(100 + (x - ax) * 400 / ((bx - ax) or 1)), round(100 + (y - ay) * 400 / ((by - ay) or 1)))
