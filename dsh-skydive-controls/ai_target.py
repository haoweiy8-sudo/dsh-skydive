"""Foreground AI composer identity and narrowly scoped, revocable input.

UIA objects are used only on the thread that acquired them. Only immutable Target
values cross threads. Neither window names, draft text nor URLs are logged.
"""
import ctypes
from dataclasses import dataclass
from pathlib import PureWindowsPath
import re
import threading
import time
from urllib.parse import urlsplit


@dataclass(frozen=True, repr=False)
class Target:
    hwnd: int
    pid: int
    editor: tuple
    document: tuple
    app: str
    page: str
    conversation: bool


class OneShot:
    """Only the local bar starts selection. A revoked generation cannot be rearmed."""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._lock = threading.RLock()
        self._epoch = 0
        self._target = self._due = None
        self._expires = 0
        self._used = False

    def cancel(self):
        with self._lock:
            self._epoch += 1
            self._target = self._due = None
            self._used = False

    def begin(self):
        with self._lock:
            self.cancel()
            self._due = self._clock() + 3
            return self._epoch

    @property
    def selecting(self):
        with self._lock:
            return self._due is not None

    def bind(self, target, epoch=None):
        with self._lock:
            if epoch is not None and epoch != self._epoch:
                return False
            if self._due is None or self._clock() < self._due:
                return False
            due, self._due = self._due, None
            if target is None or self._clock() > due + 2:
                return False
            self._target, self._expires = target, self._clock() + 30
            return True

    @property
    def active(self):
        with self._lock:
            return self._target is not None and self._clock() < self._expires

    def valid(self, epoch, target):
        with self._lock:
            return self._epoch == epoch and self.active and self._target == target

    def claim(self, target):
        with self._lock:
            if self.selecting or self._used:
                raise InterruptedError
            if self._target is None:
                return None
            if not self.valid(self._epoch, target):
                self.cancel()
                raise InterruptedError
            self._used = True
            return self._epoch

    def release(self, epoch):
        with self._lock:
            if self._epoch == epoch:
                self.cancel()


def deliver_external(request, target, adapter, check, shot):
    """Allow one write and, independently, one submit. Never replay an attempted call."""
    epoch = None
    outcome = 'blocked'

    def guard():
        check()
        if epoch is not None and not shot.valid(epoch, target):
            raise InterruptedError

    def inspect():
        guard()
        view = adapter.inspect()
        guard()
        if view is None or view.target != target:
            raise InterruptedError
        return view

    def route(view):
        button = view.button
        rid = tuple(button.GetRuntimeId()) if button is not None and hasattr(button,'GetRuntimeId') else button
        if button is not None and not rid:
            raise InterruptedError
        return ('invoke' if view.submit is not None else 'click' if button is not None else 'enter', rid)

    def before_submit():
        fresh = inspect()
        if fresh.text != request.text or getattr(fresh,'blocked',False) or route(fresh) != expected:
            raise InterruptedError
        return fresh

    try:
        epoch = shot.claim(target)
        if (target is None or request.target not in ('current', target.app) or
                request.mode not in ('draft', 'send') or not request.text.strip() or
                re.search(r'[\x00-\x1f\x7f-\x9f\u2028\u2029]', request.text)):
            return 'blocked'
        view = inspect()
        if view.text != '':
            return 'blocked'
        if view.write is not None:
            outcome = 'uncertain'
            view.write(request.text)
        elif epoch is not None:
            outcome = 'partial'
            adapter.type_text(request.text, lambda: inspect())
        else:
            return 'blocked'
        # Some providers publish the change asynchronously. Poll the value, not the action.
        for attempt in range(5):
            view = inspect()
            if view.text == request.text:
                break
            if view.text not in ('', None) and not request.text.startswith(view.text):
                return 'partial'
            if attempt < 4:
                time.sleep(.025)
        else:
            return 'partial' if view.text else 'uncertain'
        if request.mode == 'draft':
            return 'draft'
        if not target.conversation or getattr(view,'blocked',False):
            return 'manual'
        expected = route(view)
        if expected[0] != 'invoke' and epoch is None:
            return 'manual'
        outcome = 'manual'
        fresh = before_submit()
        outcome = 'uncertain'
        if expected[0] == 'invoke':
            fresh.submit()
        elif expected[0] == 'click':
            adapter.click(fresh.button, before_submit)
        else:
            adapter.enter(before_submit)
        return 'requested'
    except ReleaseFailed:
        raise
    except Exception:
        return outcome
    finally:
        if epoch is not None:
            shot.release(epoch)


_SITES = {
    'chatgpt.com': ('chatgpt', r'/c/[a-zA-Z0-9_-]+', ('/', '')),
    'claude.ai': ('claude', r'/chat/[a-zA-Z0-9_-]+', ('/new', '/', '')),
    'gemini.google.com': ('gemini', r'/app/[a-zA-Z0-9_-]+', ('/app', '/')),
    'chat.deepseek.com': ('deepseek', r'/a/chat/s/[a-zA-Z0-9_-]+', ('/', '')),
    'copilot.microsoft.com': ('copilot', r'/chats/[a-zA-Z0-9_-]+', ('/', '')),
}
_NATIVE = {app + '.exe':app for app, _, _ in _SITES.values()}
_BROWSERS = {'msedge.exe','chrome.exe','brave.exe','firefox.exe'}


def identify(executable, page):
    """Use the document URL, never a window title or a substring of the hostname."""
    exe = executable.casefold()
    app = _NATIVE.get(exe)
    if not page:
        return (app, False) if app else None
    if not app and exe not in _BROWSERS:
        return None
    url = urlsplit(page)
    site = _SITES.get(url.netloc.lower())
    if not site or url.scheme != 'https' or url.fragment or (app and app != site[0]):
        return None
    product, path, homes = site
    if re.fullmatch(path, url.path):
        return product, True
    if url.path in homes:
        return product, False
    return None


_UNSAFE = re.compile(r'address|omnibox|password|search|terminal|log ?in|sign ?in|permission|authorize|'
                     r'grant access|approval|confirm|地址|搜索|密码|验证码|登录|终端|授权|允许|权限|批准|确认', re.I)
_BRAND = r'(?:chat\s?gpt|claude|gemini|deep\s?seek|copilot)'
_PROMPT = re.compile(r'(?:message(?: '+_BRAND+r')?|(?:ask|talk to) '+_BRAND+r'|ask (?:anything|a question)|'
                     r'(?:chat|prompt) input|(?:type|write|send) (?:a |your )?(?:message|prompt)|'
                     r'输入(?:消息|提示词)|发送消息|向\s*'+_BRAND+r'\s*(?:发送消息|提问)|对话输入框|有任何问题，尽管问)', re.I)
_EDITOR_IDS = {'prompt-textarea','chat-input','userinput','chat-input-textarea'}
_SEND = re.compile(r'(?:send(?: message| prompt)?|submit prompt|发送(?:消息|提问)?|提交提示词)', re.I)


def editor_ok(el, app):
    if (el.CurrentControlType != 50004 or not el.CurrentHasKeyboardFocus or not el.CurrentIsEnabled
            or el.CurrentIsPassword or el.CurrentIsOffscreen or not el.CurrentIsKeyboardFocusable):
        return False
    desc = ' '.join((el.CurrentAutomationId or '', el.CurrentName or '', el.CurrentHelpText or '')).lower()
    if _UNSAFE.search(desc) or any(p != app and p in desc for p in _NATIVE.values()):
        return False
    return ((el.CurrentAutomationId or '').lower() in _EDITOR_IDS or
            any(_PROMPT.fullmatch((field or '').strip().rstrip('.…。！？!?'))
                for field in (el.CurrentName, el.CurrentHelpText)))


def chat_button(el):
    return el.CurrentControlType == 50000 and bool(_SEND.fullmatch((el.CurrentName or '').strip()))


@dataclass(repr=False)
class _View:
    target: Target
    text: str
    write: object
    submit: object = None
    button: object = None
    blocked: bool = False


def _buttons(walker, group):
    # Never search the transcript or the full application. Only the small local composer.
    stack = [(group, 0)]
    found = []
    count = 0
    while stack:
        parent, depth = stack.pop()
        node = walker.GetFirstChildElement(parent)
        while node:
            count += 1
            if count > 48:
                return None
            if node.CurrentControlType == 50000:
                if chat_button(node):
                    found.append(node)
                elif re.search(r'remove (?:file|attachment|image)|移除(?:文件|附件|图片)|停止生成|stop generating',
                               node.CurrentName or '', re.I):
                    return None
            elif depth < 2 and node.CurrentControlType in (50026,50033):
                stack.append((node, depth + 1))
            node = walker.GetNextSiblingElement(node)
    return found


def inspect_editor(api, hwnd, pid, executable):
    uia = api.client()
    if not uia or not hwnd or not pid:
        return None
    el = uia.GetFocusedElement()
    if not el or el.CurrentControlType != 50004 or el.CurrentIsPassword:
        return None
    editor = tuple(el.GetRuntimeId())
    node, doc, groups = el, None, []
    for _ in range(32):
        node = api.parent(uia, node)
        if not node:
            return None
        role = node.CurrentControlType
        if role == 50030:
            if doc is not None:  # embedded/nested web content
                return None
            doc = node
        elif role == 50032 and node.CurrentNativeWindowHandle == hwnd:
            if node.CurrentProcessId != pid:
                return None
            break
        elif role in (50032,50021) or (doc is None and _UNSAFE.search(node.CurrentName or '')):
            return None
        elif doc is None and role in (50026,50033) and len(groups) < 3:
            groups.append(node)
    else:
        return None
    if not editor or (doc is None and executable.lower() not in _NATIVE):
        return None
    page = ''
    document = ()
    if doc is not None:
        document = tuple(doc.GetRuntimeId())
        if not document:
            return None
        url = api.pattern(doc,10002,'IUIAutomationValuePattern')
        page = url.CurrentValue if url else doc.GetCurrentPropertyValue(30045)
        if not isinstance(page,str):
            page = ''
    site = identify(executable,page)
    if not site or not editor_ok(el,site[0]):
        return None
    value = api.pattern(el,10002,'IUIAutomationValuePattern')
    write = None
    if value:
        if value.CurrentIsReadOnly:
            return None
        text, write = value.CurrentValue, value.SetValue
    else:
        pattern = api.pattern(el,10014,'IUIAutomationTextPattern')
        if not pattern:
            return None
        text = pattern.DocumentRange.GetText(4002)
    if not isinstance(text,str):
        return None
    view = _View(Target(hwnd,pid,editor,document,site[0],page,site[1]),text,write)
    if text and site[1]:
        for group in groups:
            buttons = _buttons(uia.ControlViewWalker, group)
            if buttons is None or len(buttons) > 1:
                view.blocked = True
                break
            if buttons:
                button = buttons[0]
                if not button.CurrentIsEnabled or button.CurrentIsOffscreen:
                    view.blocked = True
                    break
                invoke = api.pattern(button,10000,'IUIAutomationInvokePattern')
                view.button = button  # retain identity even when using its background Invoke
                if invoke:
                    view.submit = invoke.Invoke
                break
    return view


class ReleaseFailed(OSError):
    """The OS accepted a down event but did not confirm either key-up attempt."""


def send_pairs(items, send):
    """One dispatch. If Windows accepted only a prefix, release just the unmatched down."""
    sent = send(items)
    if sent != len(items):
        if 0 < sent < len(items) and sent % 2:
            for _ in range(2):  # only retry the matching up, never the original action
                try:
                    if send([items[sent]]) == 1:
                        break
                except OSError:
                    pass
            else:
                raise ReleaseFailed('input release not confirmed')
        raise OSError('partial input')


def _send(items):
    from skydive_agent.actions.windows_executor import _INPUT
    events = (_INPUT * len(items))(*items)
    return ctypes.windll.user32.SendInput(len(items), events, ctypes.sizeof(_INPUT))


def _ready():
    # Do not combine a user-held modifier/button with our click or Return.
    return not any(ctypes.windll.user32.GetAsyncKeyState(key) & 0x8000
                   for key in (1,2,4,13,16,17,18,27,91,92))


class NativeInput:
    def __init__(self, send=_send, ready=_ready):
        self._send, self._ready = send, ready

    def _check(self, guard):
        view = guard()
        if not self._ready():
            raise InterruptedError
        return view

    def type_text(self, text, guard):
        from skydive_agent.actions.windows_executor import WindowsExecutor
        executor = WindowsExecutor()
        for start in range(0,len(text),32):
            events = executor._unicode_inputs(text[start:start+32])
            view = self._check(guard)
            if view is not None and view.text != text[:start]:
                raise InterruptedError
            send_pairs(events,self._send)
            if start + 32 < len(text):
                time.sleep(.025)

    def enter(self, guard):
        from skydive_agent.actions.windows_executor import WindowsExecutor
        key = WindowsExecutor()._vk_input
        self._check(guard)
        send_pairs([key(13),key(13,up=True)],self._send)

    def click_at(self, point, guard, hit):
        from skydive_agent.actions import windows_executor as w
        event = w.WindowsExecutor()._mouse_input
        x,y = w.normalize_to_win32_absolute(*point,w.get_windows_virtual_bounds())
        self._check(guard)
        if not hit():
            raise InterruptedError
        move = event(w.MOUSEEVENTF_MOVE | w.MOUSEEVENTF_ABSOLUTE | w.MOUSEEVENTF_VIRTUALDESK, x,y)
        if self._send([move]) != 1:
            raise OSError('move refused')
        self._check(guard)
        if not hit():
            raise InterruptedError
        send_pairs([event(w.MOUSEEVENTF_LEFTDOWN),event(w.MOUSEEVENTF_LEFTUP)],self._send)

    def click(self, button, guard):
        from skydive_agent.actions import background_input as bg
        rect = button.CurrentBoundingRectangle
        point = ((rect.left+rect.right)//2,(rect.top+rect.bottom)//2)
        moved = False

        def hit():
            nonlocal moved
            api, node = bg._Uia.element_at(*point)
            if (not node or not api.CompareElements(node,button) or not button.CurrentIsEnabled
                    or not chat_button(button)):
                return False
            if moved and bg.cursor_pos() != point:
                return False
            moved = True
            return True
        self.click_at(point,guard,hit)


def _process_name(pid):
    kernel = ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.OpenProcess.restype = ctypes.c_void_p
    handle = kernel.OpenProcess(0x1000,False,pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ''
    try:
        size = ctypes.c_uint32(32768)
        path = ctypes.create_unicode_buffer(size.value)
        if kernel.QueryFullProcessImageNameW(ctypes.c_void_p(handle),0,path,ctypes.byref(size)):
            return PureWindowsPath(path.value).name.lower()
        return ''
    finally:
        kernel.CloseHandle(ctypes.c_void_p(handle))


class WindowsTarget(NativeInput):
    def inspect(self):
        from skydive_agent.actions import background_input as bg
        hwnd = bg.foreground_window()
        if not hwnd:
            return None
        pid = bg._pid(hwnd)
        exe = _process_name(pid)
        if exe not in _BROWSERS and exe not in _NATIVE:
            return None
        view = inspect_editor(bg._Uia, hwnd, pid, exe)
        if (view and hwnd == bg.foreground_window() and bg._pid(hwnd) == pid and
                tuple(bg._Uia.client().GetFocusedElement().GetRuntimeId()) == view.target.editor):
            return view
        return None

    def snapshot(self):
        try:
            view = self.inspect()
            return view.target if view is not None else None
        except Exception:
            return None
