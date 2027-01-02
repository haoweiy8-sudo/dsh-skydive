"""Check what is really under a click, and choose how typed text reaches a window.

The model names every target it wants to press. Before anything is pressed, that name is compared with
the control UI Automation reports at the point. A different control is never pressed: the named one is
looked up in the same window instead, and if it is not there the model is told what it was aiming at.
Nothing here knows about a particular application.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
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
    ('*', '×', '✕', 'x', 'multiply', 'multiply by', 'multiplication', 'times', '乘', '乘以', '乘号', '乘號', '乘法', '乗算',
     '掛ける'),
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


_LABELS = ('label', 'name', 'text', 'target', 'element', 'title', 'caption', 'control', 'button')
_PLACES = ('into', 'window', 'in', 'field', 'target', 'title', 'label', 'name', 'element')
_SPOTS = ('x', 'coordinate', 'coordinates', 'position', 'point', 'at', 'pos', 'center')
_KEYS_INTO = re.compile(r'^(?:press|hotkey)\s+\S+\s+(?:in|into)\s+"([^"]+)"\s*$', re.I)


def _first(args, fields):
    return next((args[field].strip() for field in fields if isinstance(args.get(field), str) and args[field].strip()),
                '')


def _number(value):
    try:
        return float(value) if isinstance(value, str) else value
    except ValueError:
        return None


def _spot(value):
    """(x, y) of a list: a point, or the centre of a box."""
    if not isinstance(value, (list, tuple)) or len(value) not in (2, 4):
        return None
    numbers = [_number(item) for item in value]
    if not all(isinstance(item, (int, float)) for item in numbers):
        return None
    return tuple(numbers) if len(numbers) == 2 else ((numbers[0] + numbers[2]) / 2, (numbers[1] + numbers[3]) / 2)


def tidy(cmd):
    """The same action with its parts under the names used here.

    Several actions exist only as JSON, so the model often writes clicks and keys as JSON too, and it does not always
    call the parts the same: {"verb":"click","x":1,"y":2,"text":"OK"} is as clear as click 1 2 "OK".
    """
    raw = str(cmd.raw or '').strip()
    if not raw.startswith('{'):
        found = _KEYS_INTO.match(raw.replace('“', '"').replace('”', '"'))
        return replace(cmd, args={**cmd.args, 'into': found[1].strip()}) if found else cmd
    verb, args = cmd.verb.lower(), dict(cmd.args)
    if verb in (*CLICKS, 'scroll'):
        spot = (next((spot for field in _SPOTS if (spot := _spot(args.get(field)))), None)
                or (_number(args.get('x')), _number(args.get('y'))))
        args.update(zip('xy', spot))
    if verb in CLICKS:
        side = str(args.get('button') or '').lower()
        side = side if side in ('left', 'right', 'middle') else None
        args = {'x': args['x'], 'y': args['y'], **({'button': side} if side else {}),
                'label': _first({**args, 'button': None} if side else args, _LABELS)}
    elif verb == 'drag':
        ends = {}
        for end, fields, x, y in (('source', ('source', 'from', 'start'), 'x1', 'y1'),
                                  ('target', ('target', 'to', 'end'), 'x2', 'y2')):
            spot = (next((spot for field in fields if (spot := _spot(args.get(field)))), None)
                    or (_number(args.get(x)), _number(args.get(y))))
            ends |= {x: spot[0], y: spot[1], end: _first(args, fields)}
        args = ends
    elif verb == 'type':
        text = next((args[field] for field in ('text', 'value', 'content') if isinstance(args.get(field), str)), '')
        args = {'text': text, 'into': _first(args, _PLACES)}
    elif verb in ('press', 'hotkey'):
        keys = next((args[field] for field in ('keys', 'key', 'shortcut', 'combo', 'text') if args.get(field)), ())
        if isinstance(keys, str):
            keys = [keys] if len(keys.strip()) < 2 else re.split(r'\s*\+\s*|\s+', keys.strip())
        args = {'keys': [str(key).strip().lower() for key in keys if str(key).strip()], 'into': _first(args, _PLACES)}
    elif verb in ('open_app', 'open_url', 'mark', 'window', 'wait_for') and not args.get('text'):
        args['text'] = _first(args, ('name', 'label', 'title', 'target', 'window', 'app', 'url', 'value'))
    return replace(cmd, args=args)


def placed(cmd, *fields):
    """Raise TargetError when an action has no usable coordinates."""
    if not all(isinstance(cmd.args.get(field), (int, float)) for field in fields):
        raise TargetError(f'Not done: say where, with numbers for {", ".join(fields)}, as in click X Y "visible label"')


def click_label(cmd):
    """The target name the model wrote after the coordinates, or ''."""
    cmd = tidy(cmd)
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
    cmd = tidy(cmd)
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
        bg, out = self.bg, []

        def each(hwnd, _):
            hwnd, box = int(hwnd or 0), bg._RECT()
            if (not bg._skip_toplevel(hwnd) and bg._GetWindowRect(hwnd, ctypes.byref(box)) and box.right > box.left
                    and box.bottom > box.top):
                out.append((hwnd, (box.left, box.top, box.right, box.bottom)))
            return True
        bg._EnumWindows(bg.WNDENUMPROC(each), 0)
        # While Start or Search is open Windows leaves the taskbar, and that panel itself, out of its list.
        box = bg._RECT()
        for hwnd in (*self.taskbar.bars(), bg._root(bg.foreground_window() or 0)):
            if (hwnd and hwnd not in dict(out) and not bg._skip_toplevel(hwnd)
                    and bg._GetWindowRect(hwnd, ctypes.byref(box))):
                out.insert(0, (hwnd, (box.left, box.top, box.right, box.bottom)))
        return out

    def blocked(self, root):
        """Title of the dialog that keeps this window from taking input, or None."""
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
                if pattern is not None and (pattern.CurrentVerticallyScrollable
                                            or pattern.CurrentHorizontallyScrollable):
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

    def _find(self, root, kinds, hidden=None):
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
                if item.CachedIsOffscreen:
                    if hidden is not None and item.CachedIsEnabled and int(item.CachedControlType) in (EDIT, COMBO):
                        hidden.append(str(item.CachedName or '').strip())
                    continue
                box = item.CachedBoundingRectangle
                if item.CachedIsEnabled and box.right > box.left and box.bottom > box.top:
                    name, ident = str(item.CachedName or '').strip(), str(item.CachedAutomationId or '')
                    out.append(Control(taskbar.app_name(name) if taskbar.is_app(ident) else name, ident,
                                       int(item.CachedControlType), (box.left + box.right) // 2,
                                       (box.top + box.bottom) // 2))
            return out
        except Exception:
            return []

    def controls(self, root):
        return self._find(root, (*PRESSABLE, EDIT, SLIDER))

    def _hidden(self, root):
        """Text fields and drop-downs of a page that are scrolled out of view: [(name, element)]."""
        uia = self.bg._Uia.client()
        if uia is None or not root:
            return []
        try:
            wanted = uia.CreateAndCondition(uia.CreatePropertyCondition(30022, True), uia.CreateOrCondition(
                uia.CreatePropertyCondition(30003, EDIT), uia.CreatePropertyCondition(30003, COMBO)))
            found = uia.ElementFromHandle(root).FindAll(4, wanted)
            items = [found.GetElement(i) for i in range(min(found.Length, 200))]
            return [(name, item) for item in items
                    if item.CurrentIsEnabled and (name := str(item.CurrentName or '').strip())]
        except Exception:
            return []

    def page_fields(self, root):
        """In one query: the fields and drop-downs in view, and the names of those scrolled out of view."""
        hidden = []
        seen = self._find(root, (EDIT, COMBO), hidden)
        return seen, [name for name in hidden if name and not _FIND.search(name)]

    def reveal(self, root, name):
        """Scroll the page until the one field with this name is in view. False when there is none, or more than one."""
        hits = [item for label, item in self._hidden(root) if norm(label) == norm(name)]
        if len(hits) != 1:
            return False
        try:
            self.bg._Uia.pattern(hits[0], 10017, 'IUIAutomationScrollItemPattern').ScrollIntoView()
        except Exception:
            return False
        last, end = None, time.monotonic() + 1.5
        while time.monotonic() < end:  # smooth scrolling: wait until it has come to rest
            time.sleep(0.06)
            try:
                box = hits[0].CurrentBoundingRectangle
                now = box.left, box.top, bool(hits[0].CurrentIsOffscreen)
            except Exception:
                return False
            if now == last and not now[2]:
                return True
            last = now
        return False

    def choose(self, root, box, name, *, only_look=False):
        """The exact entry of a drop-down that `name` means; unless `only_look`, select it and return what is shown then."""
        uia, wanted = self.bg._Uia.client(), norm(name)
        found = uia.ElementFromHandle(root).FindAll(4, uia.CreatePropertyCondition(30003, COMBO))
        boxes = [item for item in map(found.GetElement, range(found.Length)) if norm(item.CurrentName) == norm(box.name)
                 and (r := item.CurrentBoundingRectangle).left <= box.x < r.right and r.top <= box.y < r.bottom]
        if len(boxes) != 1:
            raise TargetError(f'Not chosen: the drop-down "{box.name[:60]}" is no longer where it was. Look again')
        combo = boxes[0]
        folding = self.bg._Uia.pattern(combo, 10005, 'IUIAutomationExpandCollapsePattern')

        def entries():
            inside = combo.FindAll(4, uia.CreatePropertyCondition(30003, 50007))
            return {str(item.CurrentName or '').strip(): item
                    for item in map(inside.GetElement, range(min(inside.Length, 500)))}
        opened = False
        try:
            items = entries()
            if not items and folding is not None:
                folding.Expand()
                opened, end = True, time.monotonic() + 1.0
                while not items and time.monotonic() < end:
                    time.sleep(0.05)
                    items = entries()
            if not items:
                raise TargetError(f'Not chosen: the entries of "{box.name[:60]}" cannot be read. Open it with a click and use its entries')
            hits = ([text for text in items if norm(text) == wanted]
                    or [text for text in items if wanted and wanted in norm(text)])
            if len(hits) != 1:
                raise TargetError(f'Not chosen: "{box.name[:40]}" has {len(hits) or "no"} entries named "{name[:40]}". Its entries: '
                                  + ', '.join(f'"{text[:30]}"' for text in list(items)[:20]))
            if only_look:
                return hits[0]
            self.bg._Uia.pattern(items[hits[0]], 10010, 'IUIAutomationSelectionItemPattern').Select()
            value, end = '', time.monotonic() + 0.8
            while norm(value) != norm(hits[0]) and time.monotonic() < end:
                time.sleep(0.05)
                pattern = self.bg._Uia.pattern(combo, 10002, 'IUIAutomationValuePattern')
                value = str(pattern.CurrentValue or '') if pattern is not None else hits[0]
            return value
        except TargetError:
            raise
        except Exception as exc:
            raise TargetError(f'Not chosen: "{box.name[:60]}" did not answer ({type(exc).__name__}). Look again') from None
        finally:
            if opened:
                try:
                    if int(folding.CurrentExpandCollapseState):
                        folding.Collapse()
                except Exception:
                    pass

    def focus_text(self, root):
        """Aim typing at the only text area of a classic window that was never clicked.

        A window in the background may have no focused control; characters sent to its frame would simply be lost.
        """
        engine, bg, found = self.bg.engine(), self.bg, []
        if (engine._last_uia_point is not None or self.is_web(root)
                or 'edit' in bg._class_name(engine._keyboard_target()[0]).lower()):
            return

        def each(hwnd, _):
            hwnd = int(hwnd or 0)
            if 'edit' in bg._class_name(hwnd).lower() and ctypes.windll.user32.IsWindowVisible(wintypes.HWND(hwnd)):
                found.append(hwnd)
            return True
        ctypes.windll.user32.EnumChildWindows(wintypes.HWND(root), bg.WNDENUMPROC(each), 0)
        if len(found) == 1:
            engine._last_hwnd = found[0]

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
                send = ctypes.windll.user32.SendMessageTimeoutW
                buffer, done = ctypes.create_unicode_buffer(60001), ctypes.c_size_t()
                send.argtypes = (wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_void_p, wintypes.UINT,
                                 wintypes.UINT, ctypes.POINTER(ctypes.c_size_t))
                # WM_GETTEXT
                return buffer.value if send(focus, 0x000D, 60000, buffer, 2, 500, ctypes.byref(done)) else None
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

    def select_all(self, root):
        """Make sure that Ctrl+A selected the whole text of the field of a page; None when that cannot be read.

        The keys reach a background page only while Windows shares the state of Ctrl with it, which sometimes fails.
        Typing would then add to the old text instead of replacing it.
        """
        if not self.is_web(root) or not self.in_field(root):
            return None
        try:
            _, element = self.bg._Uia.element_at(*self.field[1:])
            pattern = element and self.bg._Uia.pattern(element, 10014, 'IUIAutomationTextPattern')
            if not pattern:
                return None
            whole = ''.join(pattern.DocumentRange.GetText(20000).split())

            def selected():
                parts = pattern.GetSelection()
                return ''.join(''.join(parts.GetElement(i).GetText(20000)
                                       for i in range(parts.Length)).split()) == whole
            for tried in range(3):
                for _ in range(3):
                    if selected():
                        return True
                    time.sleep(0.04)
                if tried < 2:
                    pattern.DocumentRange.Select()
            return False
        except Exception:
            return None

    def arrange(self, action, name):
        """Minimise, maximise, restore or resize a window."""
        return taskbar.Taskbar(self.bg).arrange(action, name)

    def look_up(self, text, at):
        """Where a text is on the screen: ((box, kind, name) or None, how many)."""
        import marking
        return marking.Finder(self.bg).find(self, text, at)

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
    cmd = tidy(cmd)
    args = cmd.args
    if 'source' in args or 'target' in args:
        return str(args.get('source') or '').strip(), str(args.get('target') or '').strip()
    names = re.findall(r'"((?:[^"\\]|\\.)*)"', str(cmd.raw or '').replace('“', '"').replace('”', '"'))
    return (names + ['', ''])[0].strip(), (names + ['', ''])[1].strip()


def _heads(title, x, y, pieces):
    """An empty spot belongs to the area under this title: no other text or control is nearer to it."""
    def far(item):
        return (item.x - x) ** 2 + (item.y - y) ** 2
    return title.y <= y and not any(item.name and norm(item.name) != norm(title.name) and far(item) <= far(title)
                                    for item in pieces)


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
    return (screen.root_at(item.x, item.y) == root
            and (not seen.name or same(item.name, seen) or norm(seen.name) == norm(item.name)))


@dataclass(frozen=True)
class Aim:
    control: Control
    root: int
    moved: bool = False
    checked: bool = True


def mouse_spot():
    """Where the user's own mouse is; background actions never move it."""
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
                          'name. Check the screenshot; if the point is right, repeat the same click alone and name it by what it does, such as "next page icon"', unnamed=root)
    raise TargetError(f'Not clicked: that point is "{here.name[:60]}", not "{label[:60]}", and no control with that name was '
                      f'found. Look again; if "{here.name[:60]}" is the one you want, repeat with exactly that name')


@dataclass(frozen=True)
class Typing:
    text: str
    root: int
    keys: tuple = ()      # on-screen keys to press instead of posting characters
    field: Control | None = None  # a named field to select first
    choice: bool = False  # `field` is a drop-down and `text` one of its entries
    scrolled: bool = False  # the page was scrolled to bring the field into view


def _window(screen, name, done='Not typed'):
    wanted, windows = norm(name), screen.windows()
    exact = [root for root, title in windows if norm(title) == wanted]
    if exact:
        return exact[0]
    if len(wanted) < 2:
        return 0
    near = [root for root, title in windows if wanted in norm(title)]
    if len(near) > 1:
        raise TargetError(f'{done}: several windows match "{name[:60]}". Use the full window title')
    return near[0] if near else 0


def _titles(screen):
    seen = ', '.join(f'"{title[:60]}"' for title in screen.visible())
    return f'. Windows on the screen: {seen}' if seen else ''


def _places(screen, opened):
    """Windows where a field may be meant by its name alone: the one that is worked in, else those in view."""
    base = screen.keyboard() or (screen.front() if opened else 0)
    shown_now = screen.visible()
    return [base] if base else [root for root, title in screen.windows() if title in shown_now][:4]


def _named_fields(screen, name, places, *, whole=False):
    """([(window, field)], whether a page was scrolled for it). With `whole` only the name on the screen counts, all of it."""
    def named():
        return [(root, item) for root in places for item in _unique(name, screen.controls(root))
                if (item.edit or item.kind == COMBO) and (not whole or norm(item.name) == norm(name))]
    found = named()
    if not found and sum(bool(screen.reveal(root, name)) for root in places if screen.is_web(root)) == 1:
        return named(), True
    return found, False


def _field_over_window(screen, name, opened):
    """(window, field, scrolled) when `name` is a field although a window title has these words too, else (0, None, False).

    The field "会议室" on the page "会议室预订" is meant by its name. Taken for the window, the text would go into
    whatever field was filled last.
    """
    wanted, windows = norm(name), screen.windows()
    same_title = [root for root, title in windows if norm(title) == wanted][:1]
    near = [root for root, title in windows if wanted in norm(title)] if len(wanted) > 1 and not same_title else []
    if same_title:
        if ' - ' in wanted:  # "report.xlsx - Excel" is no name of a field, and looking through a big window takes time
            return 0, None, False
        found, scrolled = _named_fields(screen, name, same_title, whole=True)
        return (*found[0], scrolled) if len(found) == 1 else (0, None, False)
    places = _places(screen, opened) if near else []
    for group in (places, [root for root in near if root not in places]):
        found, scrolled = _named_fields(screen, name, group, whole=True)
        if len(found) > 1:
            raise TargetError(f'Not typed: {len(found)} text fields are named "{name[:60]}". Click the one you mean, then type '
                              'without "into"')
        if found:
            return (*found[0], scrolled)
    return 0, None, False

def field_elsewhere(screen, name, front):
    """Another window in view that holds the only field with just this name, or 0. `front` does not have it.

    The window in front may be a small one of another program, such as song words, while the form beside it is meant.
    """
    try:
        if _window(screen, name) or _named_fields(screen, name, [front])[0]:
            return 0
    except TargetError:
        return 0
    shown_now = screen.visible()
    places = [root for root, title in screen.windows() if title in shown_now and root != front and not screen.is_taskbar(root)]
    found = [root for root in places for item in screen.controls(root)
             if (item.edit or item.kind == COMBO) and norm(item.name) == norm(name)]
    return found[0] if len(found) == 1 else 0


def plan_typing(screen, text, into='', *, opened=False):
    """Choose the window and the way to deliver `text`; raises TargetError when it would go astray."""
    field, scrolled = None, False
    if into:
        root, field, scrolled = _field_over_window(screen, into, opened)
        root = root or _window(screen, into)
        if not root:
            found, scrolled = _named_fields(screen, into, _places(screen, opened))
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
    if field is not None and field.kind == COMBO:
        return Typing(text, root, field=field, choice=True, scrolled=scrolled)
    if field is None and screen.is_web(root) and not screen.in_field(root):
        # Letters that reach a page outside its fields are shortcuts there ("e" archives, "#" deletes).
        fields = text_fields(screen, root)
        if len(fields) != 1:
            named = ', '.join(f'"{item.name[:40]}"' for item in fields if item.name)
            raise TargetError('Not typed: no text field of this window is selected. Click the field first'
                              + (f', or use its name: type "text" into one of {named}' if named else ''))
        field = fields[0]
    if field is not None or not screen.needs_controls(root) or screen.field_selected(root):
        return Typing(text, root, field=field, scrolled=scrolled)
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


def plan_press(screen, keys, into='', *, opened=False):
    """Window for a key press, or the on-screen key that stands for it; raises TargetError."""
    root = _window(screen, into, 'Not pressed') if into else screen.keyboard() or (screen.front() if opened else 0)
    if not root:
        why = f'no window is called "{into[:60]}"' if into else 'it is not clear which window should receive this'
        raise TargetError(f'Not pressed: {why}. Name it: hotkey {"+".join(keys)} into "window title"' + _titles(screen))
    if not screen.needs_controls(root):
        return Typing('', root)
    single = {'enter': '\n', 'return': '\n', 'plus': '+', 'minus': '-'}.get(keys[0], keys[0]) if len(keys) == 1 else ''
    if len(single) == 1 and not screen.field_selected(root):
        return Typing(single, root, keys=on_screen_keys(single, screen.controls(root)))
    raise TargetError('Not pressed: this window takes no background key presses. Click its controls by name instead')


_BLANK = re.compile(r'空白(?:工作簿|文档|演示文稿)|空白のブック|白紙の文書|新しいプレゼンテーション|blank (?:workbook|document|presentation)', re.I)


def blank_tile(screen, root, keys):
    """The tile that does what ctrl+n means on the start page of an Office program, which takes that shortcut without any effect."""
    if sorted(keys) not in (['ctrl', 'n'], ['control', 'n']):
        return None
    found = {(item.x, item.y): item for item in screen.controls(root) if _BLANK.fullmatch(item.name.strip())}
    return next(iter(found.values())) if len(found) == 1 else None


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
        fields = []
        if screen.is_web(root):
            seen, hidden = screen.page_fields(root)
            fields = [f'"{item.name[:40]}"' for item in seen
                      if item.edit and item.name and not _FIND.search(item.name)][:12]
            fields += [f'"{item.name[:40]}" (drop-down)' for item in seen if item.kind == COMBO and item.name][:6]
            fields += [f'"{name[:40]}" (out of view)' for name in dict.fromkeys(hidden)][:12]
        parts.append(f'"{title[:60]}"' + (f' (its text fields: {", ".join(fields)}; use the field name as the window title)' if fields else ''
                                          ) + (' (its on-screen keys count as a keyboard: send the whole expression in ONE `type` '
                                          'line, do not click the keys)' if keypad else ''))
    return ('Windows on the screen that `type "text" into "window title"` can reach: ' + '; '.join(parts) if parts
            else '')


def shown(screen, root):
    """One line with the text a window shows now."""
    seen = list(dict.fromkeys(re.sub(r'\s+', ' ', text) for text in screen.texts(root)))
    return ' | '.join(seen)[:200]


def model_point(point, x, y):
    """Screenshot coordinates of a physical point; `point` maps the other way and is linear."""
    (ax, ay), (bx, by) = point(100, 100), point(500, 500)
    return (round(100 + (x - ax) * 400 / ((bx - ax) or 1)), round(100 + (y - ay) * 400 / ((by - ay) or 1)))
