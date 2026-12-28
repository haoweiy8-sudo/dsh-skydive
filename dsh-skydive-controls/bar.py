"""Muted-by-default DSH companion. Only the Tk thread mutates the view."""
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
from queue import Empty, SimpleQueue
import re
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))  # DSH starts this file in isolated mode, which leaves it out

from phrases import is_close

LEAVE_S, LEAVE_READING_S = 8, 25  # countdown before the bar closes itself; longer when an answer is on the screen

INTRO = ('点左边的圆标，可以看用量、打开设置或关闭。拖动可以换位置，下次还在那里。\n'
         '开麦或执行任务时会读取屏幕，并把文字和截图发给所选模型。连按两次 Esc 全部停止。')  # once, on the first start

LABELS = {  # the state of the bar
    'paused': '控制电脑', 'starting': '准备中…', 'listening': '正在听，请说', 'working': '随时可以改要求',
    'stopping': '正在停止…', 'closed': '已关闭',
}
ISSUES = {  # why it stopped
    'mic': '麦克风不可用', 'model': '语音模型不可用', 'bridge': '模型服务不可用', 'route': '所选模型不可用',
    'failed': '启动或执行失败', 'locked': '桌面已锁定', 'release_failed': '已停 · 请手动松开键鼠',
}
FEEDBACK = {  # what became of a sentence for a chat, a selection or the memory
    'blocked': '未提交 · 请核对口令、会话权限和空输入框', 'draft': '已填入草稿 · 未发送',
    'requested': '已请求提交 · 请在目标聊天确认', 'partial': '可能只写入部分文字 · 请核对，未重试',
    'uncertain': '结果未确认 · 请先核对聊天，未重试', 'manual': '已填草稿 · 请手动发送',
    'unrecognized': '未识别到 AI 聊天框 · 未接管', 'changed': '目标已变 · 已取消接管', 'expired': '接管已过期',
    'cancelled': '已取消接管', 'halted': '已停止当前任务', 'declined': '你没有批准，任务已停止',
    'cleared': '已清除屏幕标注', 'remembered': '已记住（只存在本机）', 'forgotten': '本机记忆已清空',
    'dropped': '已取消排队的任务', 'memory_off': '记忆功能已关闭，可在设置中打开',
    'mic_failed': '麦克风打不开，仍可打字',
}
AI_NAMES = {  # chats that can be taken over
    'chatgpt': 'ChatGPT', 'claude': 'Claude', 'gemini': 'Gemini', 'deepseek': 'DeepSeek', 'copilot': 'Copilot',
}


def command_lines(stream):
    # Windows named pipes can report seekable() == True; use their actual handle.
    try:
        descriptor = stream.fileno() if sys.platform == 'win32' else None
    except OSError:  # in-memory byte streams have no descriptor
        descriptor = None
    if descriptor is None:
        yield from stream
        return
    # A pending synchronous read on the Windows Host pipe can block native
    # DLL initialization (including NumPy). Never wait in ReadFile for input.
    import _winapi
    import msvcrt
    handle = msvcrt.get_osfhandle(descriptor)
    pending = b''
    while True:
        available, _ = _winapi.PeekNamedPipe(handle, 0)
        if not available:
            time.sleep(0.025)
            continue
        chunk = stream.read(min(available, 256))
        if not chunk:
            return
        *lines, pending = (pending + chunk).split(b'\n')
        for line in lines:
            yield line + b'\n'
        if len(pending) > 64:
            return  # invalid protocol, shut down rather than grow the queue


def read_commands(stream, commands):
    try:
        for line in command_lines(stream):
            if line == b'close\n':
                return
            if line in (b'listen\n', b'pause\n', b'focus\n'):
                commands.put(line.strip().decode('ascii'))
            elif re.fullmatch(rb'ack [a-f0-9]{32} (?:draft|requested|blocked|uncertain)\n', line):
                commands.put(tuple(line.decode('ascii').split()))
    except OSError:
        pass
    finally:
        commands.put('close')


class FocusKeeper:
    """While a task runs, take the keyboard back when an app it operates grabs it. The user's own switch always wins."""

    def __init__(self, probe):
        self.probe = probe  # () -> (the bar has the keyboard, the user clicked or used Alt/Win since the last call)
        self.held = False

    def step(self, working, enabled):
        own, switched = self.probe()
        if own:
            self.held = True
        elif switched or not (working and enabled):
            self.held = False
        return self.held and not own


def focus_probe():
    user32 = ctypes.windll.user32
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetAsyncKeyState.restype = ctypes.c_short
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(wintypes.HWND(user32.GetForegroundWindow()), ctypes.byref(pid))
    switched = [user32.GetAsyncKeyState(key) & 0x8001 for key in (0x01, 0x02, 0x04, 0x12, 0x5B, 0x5C)]
    return pid.value == os.getpid(), any(switched)


def shell_panel():
    """Start, search, quick settings, task view and widgets close themselves as soon as they lose the keyboard."""
    from taskbar import PANELS
    user32, name = ctypes.windll.user32, ctypes.create_unicode_buffer(120)
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetClassNameW(wintypes.HWND(user32.GetForegroundWindow()), name, 120)
    return name.value in PANELS


class BarState:
    def __init__(self, factory, notify):
        self.factory = factory
        self.notify = notify
        self.state = 'paused'
        self.session = None
        self.closing = False
        self.ready_at = 0
        self.error = None
        self.notice = None
        self.handoff = None
        self.draft = None  # typed text not yet picked up by a running session
        self.leave = self.leave_due = None  # see VoiceSession.leave
        self.answered = False

    @property
    def mic_on(self):
        return bool(self.session is not None and getattr(self.session, 'mic_on', False))

    def send(self, text):
        """Hand typed text to the session, starting one without a microphone if needed.

        False means nothing was accepted, so the caller must keep the text in the box.
        """
        text = text.strip()
        if not text or self.closing or self.state in ('closed', 'stopping'):
            return False
        if is_close(text):  # needs no session, and ends a running one like the close button
            self.command('close')
            return True
        if self.session is not None:
            return bool(self.session.submit(text))
        self.draft = text
        self._start(first=text)
        return True

    def take_draft(self):
        """Give back typed text whose session ended before starting it."""
        draft, self.draft = self.draft, None
        return draft

    def toggle_mic(self):
        """The bar's own microphone button: mute during a task without ending the task."""
        if self.state == 'paused':
            self.command('listen')
        elif self.session is not None and self.state == 'working':
            self.session.set_mic(not self.mic_on)
        elif self.session is not None and self.state == 'listening' and not self.mic_on:
            self.session.set_mic(True)
        else:
            self.command('pause')

    def stop_task(self):
        if self.session is not None and self.state == 'working':
            self.session.stop_task()

    def stay(self):
        """The user does not want the bar to close itself now."""
        self.leave = self.leave_due = None
        if self.session is not None:
            self.session.leave = None

    def leaving(self, typing=False):
        """Seconds until the bar closes itself, or None. Closes it when the time has come."""
        if self.closing or self.state == 'closed':
            return None
        if self.session is not None:
            self.leave = getattr(self.session, 'leave', None)
            self.answered = bool(getattr(self.session, 'said', False))
        if self.leave == 'now':
            self.command('close')
        elif self.leave == 'done' and typing:
            self.stay()
        elif self.leave == 'done' and self.state in ('listening', 'paused'):
            now = time.monotonic()
            if self.leave_due is None:
                self.leave_due = now + (LEAVE_READING_S if self.answered else LEAVE_S)
            if now < self.leave_due:
                return int(self.leave_due - now + .999)
            self.command('close')
        else:
            self.leave_due = None
        return None

    def manual_select(self):
        if self.session and self.state == 'listening' and not self.closing:
            self.session.select_once()

    def _set(self, state, error=None, notice=None, handoff=None):
        self.handoff = handoff if state == 'working' else None
        if state == 'paused':
            self.ready_at = time.monotonic() + 0.6
        if notice is not None or state in ('starting', 'listening', 'closed'):
            self.notice = notice
        if state == 'working':
            self.draft = None
        self.error = error
        self.state = state
        self.notify(state, error)

    def command(self, op):
        if self.state == 'closed' or self.closing:
            return
        if isinstance(op, tuple) and len(op) == 3 and op[0] == 'ack':
            if self.session and self.state in ('working', 'listening'):
                self.session.ack(op[1], op[2])
        elif op == 'listen' and self.state == 'paused':
            # Reject a rebound from either UI without leaving Host in 'starting'.
            if time.monotonic() < self.ready_at:
                self.notify('paused', self.error)
                return
            self._start()
        elif op in ('pause', 'close'):
            self.closing = op == 'close'
            if self.session is None:
                if self.closing:
                    self._set('closed')
            elif self.state != 'stopping':
                self._set('stopping')
                self.session.stop()

    def _start(self, **options):
        self.leave = self.leave_due = None
        self._set('starting')

        def report(state, error=None, notice=None, handoff=None):
            if self.session is not session:
                return
            if state == 'paused':
                self.leave = getattr(session, 'leave', None)
                self.session = None
                self._set('closed' if self.closing else 'paused', error, notice)
            elif self.state != 'stopping' and state in ('listening', 'working', 'stopping'):
                self._set(state, error, notice, handoff)

        try:
            session = self.session = self.factory(report, **options)
            session.start()
        except Exception:
            self.session = None
            self._set('paused', 'failed')


def prepare_process():
    """Real pixels on every screen, and a taskbar button of its own instead of Python's."""
    try:
        aware = ctypes.windll.user32.SetProcessDpiAwarenessContext
        aware.argtypes = (ctypes.c_void_p,)
        aware.restype = ctypes.c_bool
        aware(ctypes.c_void_p(-4))
    except (OSError, AttributeError):
        pass
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('DSH.Skydive')
    except (OSError, AttributeError):
        pass


def main():
    # Keep the protocol channel separate from any diagnostics printed by libraries.
    pipe = os.fdopen(os.dup(1), 'w', encoding='ascii', buffering=1)
    with open(os.devnull, 'w') as sink:
        os.dup2(sink.fileno(), 1)
    import tkinter as tk
    # Pillow draws the round shapes; load it while Tk starts, so the bar does not open later because of it.
    threading.Thread(target=__import__, args=('PIL.ImageTk',), daemon=True).start()
    from settings import Memory, load_place, load_settings, save_place, save_settings, changed
    from bar_view import BarView, RADIUS
    from skin import Skin
    prepare_process()
    root = tk.Tk()
    root.withdraw()
    root.title('DSH Skydive')
    try:
        # the pointer it works with
        root.iconbitmap(default=os.path.join(os.path.dirname(os.path.abspath(__file__)), 'pointer.ico'))
    except tk.TclError:
        pass
    root.overrideredirect(True)
    root.attributes('-topmost', True)
    settings = load_settings()
    memory = Memory()
    try:
        from cursor_overlay import CursorOverlay
        cursor = CursorOverlay(root)
    except Exception:
        # The control bar and voice commands still work if transparency is unavailable.
        from cursor_overlay import NullCursor
        cursor = NullCursor()

    def keep_style(text, bg):
        nonlocal settings
        try:
            settings = changed(settings, noteText=text, noteBg=bg)
            save_settings(settings)
        except (ValueError, OSError):
            pass  # the new colours still apply until the bar closes

    try:
        from annotations import NoteOverlay
        notes = NoteOverlay(root, text_color=settings.noteText, bg_color=settings.noteBg, on_style=keep_style)
    except Exception:
        from annotations import NullNotes
        notes = NullNotes()
    commands = SimpleQueue()
    reports = SimpleQueue()
    shutdown_at = None

    def make_voice(report, first=None):
        from voice import VoiceSession
        return VoiceSession(lambda *args: reports.put((report, args)), cursor=cursor, notes=notes,
                            settings=settings, memory=memory, mic=first is None, first=first)

    broken_off = memory.last_task() if settings.memory else None  # from before the bar was closed

    def hint():
        """One line under the input: the most urgent thing first."""
        nonlocal broken_off
        session, value = state.session, state.state
        if session is not None:
            broken_off = None  # taken up again, or something else came first
            if session.shot.selecting:
                remaining = max(0, int(session.selection_due - time.monotonic() + .999))
                return f'{remaining} 秒内点击目标 AI 聊天框 · 选取期间不执行指令 · Esc 停止', 'warn'
            if session.shot.active:
                return f'接管一次 · {AI_NAMES.get(session.selected_app,"AI")} · 将按需使用真实键鼠 · Esc 停止', 'warn'
            if session.yielding and value == 'working':
                return '你正在操作，已让出 · 停手后自动继续', 'warn'
            if value == 'working' and session.resume_due:
                left = max(0, int(session.resume_due - time.monotonic() + .999))
                return f'模型服务暂时没有回应 · {left} 秒后自动接着做', 'warn'
            if value == 'working':
                from voice import amount
                parts = []
                if session.queue:
                    parts.append(f'后面还有 {len(session.queue)} 件')
                if session.leave_after:
                    parts.append('做完后关闭自己')
                if session.tokens:
                    limit = settings.usagePause * 1000
                    parts.append(f'第 {session.turns} 轮')
                    parts.append(f'已用 {amount(session.tokens)}' + (f' / {amount(limit)}' if limit else '') + ' token')
                line = ' · '.join(parts) or '正在开始…'
                return line + (f'\n{session.brief[:160]}' if session.brief else ''), 'soft'
            if value == 'listening' and session.feedback:
                return FEEDBACK.get(session.feedback, ''), 'note'
        if state.notice and value in ('listening', 'paused'):
            return state.notice['text'], 'warn'
        if broken_off and session is None and not state.notice:
            return f'上次没做完：{broken_off[0][:60]}\n说或打「继续」可以接着做', 'note'
        return '打字按回车发送，或开麦说话\n说「在 DSH 输入…」只填草稿，「发给…」可提交一次', 'soft'

    def update_view():
        session, value = state.session, state.state
        armed = session is not None and (session.shot.selecting or session.shot.active)
        on = state.mic_on
        view.show_buttons(working=value == 'working', mic_on=on, mic_enabled=value not in ('stopping', 'closed'),
                          mic_text='准备中' if value == 'starting' else '静音' if on else '开麦', armed=armed,
                          can_take_over=session is not None and value == 'listening' and on)
        view.show_hint(*hint())
        limit = settings.usagePause * 1000
        view.show_work(value == 'working',
                       (session.tokens - session._token_mark) / limit if limit and session is not None else 0)
        prompt = session.prompt if session is not None else None
        question = None
        if prompt:
            left = max(0, int(prompt['due'] - time.monotonic() + .999))
            question = (f"需要你确认（{reasons.get(prompt['reason'], '下一步')}）：{prompt['detail'] or '未命名控件'}"
                        f" · {left} 秒后视为取消")
        left = state.leaving(typing=bool(entry.get().strip())) if question is None else None
        if left is not None:
            view.show_question(f'都做完了 · {left} 秒后关闭自己', '现在关闭', '先不关', calm=True)
        elif view.show_question(question):
            root.lift()
            root.bell()
        view.refresh()
        view.settle(notes.room)

    def render(value, error=None):
        nonlocal shutdown_at
        active = value in ('starting', 'listening', 'working')
        label = LABELS[value]
        view.show_status(ISSUES.get(error, label),
                         'bad' if error else 'busy' if value == 'working' else 'ok' if active else 'idle')
        message = {'state':value, 'error':error, 'notice':state.notice, 'mic':state.mic_on}
        if state.handoff:
            message['handoff'] = state.handoff
        try:
            print(json.dumps(message, ensure_ascii=True), file=pipe, flush=True)
        except OSError:
            commands.put('close')
        shutdown_at = time.monotonic() + 2.5 if value == 'stopping' else None
        if value == 'paused':
            draft = state.take_draft()
            if draft and not entry.get().strip():
                entry.delete(0, 'end')
                entry.insert(0, draft)  # nothing ran, so give the words back
        if value == 'closed':
            root.quit()

    def answer(allowed):
        session = state.session
        if session is not None and session.prompt:
            session.answer(session.prompt['id'], allowed)
        elif state.leave == 'done':
            state.command('close') if allowed else state.stay()

    def send():
        text = entry.get()
        if state.send(text):
            entry.delete(0, 'end')

    def focus_entry():
        root.deiconify()
        root.lift()
        entry.focus_force()

    def open_settings():
        nonlocal settings
        from settings_window import SettingsWindow

        def save(new):
            nonlocal settings
            save_settings(new)
            settings = new
            if state.session is not None:
                state.session.settings = new  # takes effect from the next step or task
        SettingsWindow.show(root, settings, save, memory, skin)

    from guard import REASONS as reasons
    state = BarState(make_voice, render)
    skin = Skin(root)
    view = BarView(root, skin, mic=state.toggle_mic, stop=state.stop_task, takeover=state.manual_select,
                   settings=open_settings,
                   close=lambda: state.command('close'), send=send, answer=answer,
                   moved=lambda middle, top: save_place(middle=middle, top=top))
    entry = view.entry
    root.protocol('WM_DELETE_WINDOW', lambda: state.command('close'))
    view.show_status(LABELS['paused'], 'idle')
    known = load_place()
    update_view()
    view.place((known['middle'], known['top']) if 'top' in known else None)

    keeper = FocusKeeper(focus_probe)

    def tick():
        # Handle incoming stops before any queued callbacks from the voice thread.
        try:
            while True:
                op = commands.get_nowait()
                if op == 'focus':
                    focus_entry()
                else:
                    state.command(op)
        except Empty:
            pass
        try:
            while True:
                report, args = reports.get_nowait()
                report(*args)
        except Empty:
            pass
        if shutdown_at and time.monotonic() >= shutdown_at:
            os._exit(2)  # fail closed if an audio driver or model blocks cleanup
        try:
            if keeper.step(state.state == 'working', settings.keepFocus) and not shell_panel():
                focus_entry()
        except Exception:
            pass  # losing the keyboard is an inconvenience, not a reason to stop
        if state.state != 'closed':
            update_view()
            root.after(35, tick)

    root.attributes('-alpha', .996)  # a layered window, see Veil
    root.deiconify()
    root.update_idletasks()
    skin.cut_corners(root, RADIUS)
    try:
        skin.add_shadow(root, RADIUS)
    except Exception:
        pass  # decoration only
    try:
        from annotations import exclude_from_capture, toplevel_handle
        exclude_from_capture(toplevel_handle(root))  # the model never sees or clicks its own controls
        import guard
        from layered import Veil
        guard.aside = Veil(toplevel_handle(root))
    except Exception:
        pass
    render('paused')
    if not known['intro']:
        notes.say(INTRO)
        save_place(intro=True)
    # Keep PeekNamedPipe's available count consistent with the next raw read.
    reader = os.fdopen(os.dup(0), 'rb', buffering=0)
    threading.Thread(target=read_commands, args=(reader, commands), daemon=True).start()
    try:
        # Load the speech models in the background now; the microphone stays closed until listen.
        import voice
        voice.WARM.preload()
    except Exception:
        pass  # the first listen reports any load failure
    root.after(35, tick)
    root.mainloop()
    root.destroy()
    pipe.close()
    # The microphone and any task have already ended; do not wait for an unfinished background model load.
    os._exit(0)


if __name__ == '__main__':
    main()
