"""Muted-by-default DSH companion. Only the Tk thread mutates the view."""
import json
import os
from pathlib import Path
from queue import Empty, SimpleQueue
import re
import sys
import threading
import time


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
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetAsyncKeyState.restype = ctypes.c_short
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(wintypes.HWND(user32.GetForegroundWindow()), ctypes.byref(pid))
    switched = [user32.GetAsyncKeyState(key) & 0x8001 for key in (0x01, 0x02, 0x04, 0x12, 0x5B, 0x5C)]
    return pid.value == os.getpid(), any(switched)


def shell_panel():
    """Start, search, quick settings, task view and widgets close themselves as soon as they lose the keyboard."""
    import ctypes
    from ctypes import wintypes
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
        self._set('starting')

        def report(state, error=None, notice=None, handoff=None):
            if self.session is not session:
                return
            if state == 'paused':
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


def main():
    # Keep the protocol channel separate from any diagnostics printed by libraries.
    pipe = os.fdopen(os.dup(1), 'w', encoding='ascii', buffering=1)
    with open(os.devnull, 'w') as sink:
        os.dup2(sink.fileno(), 1)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import tkinter as tk
    import ctypes
    from settings import Memory, load_settings, save_settings, changed
    try:
        aware = ctypes.windll.user32.SetProcessDpiAwarenessContext
        aware.argtypes = (ctypes.c_void_p,)
        aware.restype = ctypes.c_bool
        aware(ctypes.c_void_p(-4))
    except (OSError, AttributeError):
        pass
    root = tk.Tk()
    root.withdraw()
    root.title('DSH Skydive')
    root.overrideredirect(True)
    root.attributes('-topmost', True)
    root.configure(bg='#19212e', padx=12, pady=8)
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

    labels = {'paused':'待命 · 麦克风关', 'starting':'准备中…', 'listening':'正在听取',
              'working':'执行中', 'stopping':'正在停止…', 'closed':'已关闭'}
    issues = {'mic':'麦克风不可用', 'model':'语音模型不可用', 'bridge':'模型服务不可用', 'route':'所选模型不可用',
               'failed':'启动或执行失败', 'locked':'桌面已锁定', 'release_failed':'已停 · 请手动松开键鼠'}
    feedback = {'blocked':'未提交 · 请核对口令、会话权限和空输入框', 'draft':'已填入草稿 · 未发送',
                'requested':'已请求提交 · 请在目标聊天确认', 'partial':'可能只写入部分文字 · 请核对，未重试',
                'uncertain':'结果未确认 · 请先核对聊天，未重试', 'manual':'已填草稿 · 请手动发送',
                'unrecognized':'未识别到 AI 聊天框 · 未接管', 'changed':'目标已变 · 已取消接管',
                'expired':'接管已过期', 'cancelled':'已取消接管', 'halted':'已停止当前任务',
                'declined':'你没有批准，任务已停止', 'cleared':'已清除屏幕标注', 'remembered':'已记住（只存在本机）',
                'forgotten':'本机记忆已清空', 'memory_off':'记忆功能已关闭，可在设置中打开', 'mic_failed':'麦克风打不开，仍可打字'}
    names = {'chatgpt':'ChatGPT', 'claude':'Claude', 'gemini':'Gemini', 'deepseek':'DeepSeek', 'copilot':'Copilot'}
    shown_prompt = None

    def hint():
        """One line under the input: the most urgent thing first."""
        session, value = state.session, state.state
        if session is not None:
            if session.shot.selecting:
                remaining = max(0, int(session.selection_due - time.monotonic() + .999))
                return f'{remaining} 秒内点击目标 AI 聊天框 · 选取期间不执行指令 · Esc 停止', '#ffcf81'
            if session.shot.active:
                return f'接管一次 · {names.get(session.selected_app,"AI")} · 将按需使用真实键鼠 · Esc 停止', '#ffcf81'
            if session.yielding and value == 'working':
                return '你正在操作，已让出 · 停手后自动继续', '#ffcf81'
            if value == 'working':
                used = f' · 约 {session.tokens / 1000:.1f} 千 token' if session.tokens else ''
                return f'可随时说话或打字改变方向 · 连按两次 Esc 全部停止{used}', '#b6d7fc'
            if value == 'listening' and session.feedback:
                return feedback.get(session.feedback, ''), '#b6d7fc'
        if state.notice and value in ('listening', 'paused'):
            return state.notice['text'], '#ffd3a8'
        return '打字按回车发送，或开麦说话 · 说「在 DSH 输入…」只填草稿，「发给…」可提交一次', '#b6d7fc'

    def update_view():
        nonlocal shown_prompt
        session, value = state.session, state.state
        armed = session is not None and (session.shot.selecting or session.shot.active)
        takeover.configure(text='取消接管' if armed else '接管一次', bg='#a34d20' if armed else '#344766',
                           state='normal' if session is not None and value == 'listening' and state.mic_on else 'disabled')
        halt.configure(state='normal' if value == 'working' else 'disabled')
        on = state.mic_on
        mic.configure(text='准备中' if value == 'starting' else '静音' if on else '开麦',
                      state='disabled' if value in ('stopping', 'closed') else 'normal',
                      bg='#9d3045' if on else '#2453ab')
        text, tint = hint()
        info.configure(text=text, fg=tint)
        prompt = session.prompt if session is not None else None
        if prompt:
            left = max(0, int(prompt['due'] - time.monotonic() + .999))
            ask_text.configure(text=f"需要你确认（{reasons.get(prompt['reason'], '下一步')}）：{prompt['detail'] or '未命名控件'} · {left} 秒后视为取消")
            if shown_prompt != prompt['id']:
                shown_prompt = prompt['id']
                ask_row.grid(row=2, column=0, columnspan=7, sticky='we', pady=(6, 0))
                root.lift()
                root.bell()
        elif shown_prompt:
            shown_prompt = None
            ask_row.grid_remove()

    def render(value, error=None):
        nonlocal shutdown_at
        active = value in ('starting', 'listening', 'working')
        label = labels[value]
        if value == 'working' and not state.mic_on:
            label = '执行中 · 麦克风关'
        status.configure(text=issues.get(error, label), fg='#ffb4a8' if error else '#76e4c4' if active else '#c1cbd8')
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

    def send(_event=None):
        text = entry.get()
        if state.send(text):
            entry.delete(0, 'end')
        return 'break'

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
        SettingsWindow.show(root, settings, save, memory)

    from guard import REASONS as reasons
    state = BarState(make_voice, render)
    widget = dict(bg='#19212e', fg='#f0f4f9', font=('Microsoft YaHei UI', 10))
    title = tk.Label(root, text='DSH Skydive', cursor='fleur', **widget)
    title.grid(row=0, column=0, padx=(0, 10))
    status = tk.Label(root, width=17, anchor='w', cursor='fleur', **widget)
    status.grid(row=0, column=1)
    button = dict(relief='flat', bd=0, padx=9, pady=4, cursor='hand2', fg='white',
                  activebackground='#425675', activeforeground='white', disabledforeground='#7f8da3',
                  font=widget['font'])
    mic = tk.Button(root, command=state.toggle_mic, takefocus=False, **button)
    mic.grid(row=0, column=2, padx=(0, 7))
    halt = tk.Button(root, text='停止', bg='#7c3a2a', command=state.stop_task, takefocus=False, **button)
    halt.grid(row=0, column=3, padx=(0, 7))
    takeover = tk.Button(root, text='接管一次', command=state.manual_select, takefocus=False,
                         bg='#344766', state='disabled', **button)
    takeover.grid(row=0, column=4, padx=(0, 7))
    tk.Button(root, text='设置', bg='#313f53', command=open_settings, takefocus=False,
              **button).grid(row=0, column=5, padx=(0, 7))
    tk.Button(root, text='关闭', bg='#313f53', command=lambda: state.command('close'), takefocus=False,
              **button).grid(row=0, column=6)
    line = tk.Frame(root, bg=widget['bg'])
    line.grid(row=1, column=0, columnspan=7, sticky='we', pady=(7, 0))
    line.columnconfigure(0, weight=1)
    entry = tk.Entry(line, bg='#263246', fg='#ffffff', insertbackground='#ffffff', relief='flat',
                     font=('Microsoft YaHei UI', 11))
    entry.grid(row=0, column=0, sticky='we', ipady=5)
    tk.Button(line, text='发送', bg='#2453ab', command=send, takefocus=False,
              **button).grid(row=0, column=1, padx=(7, 0))
    entry.bind('<Return>', send)
    entry.bind('<KP_Enter>', send)
    entry.bind('<ButtonPress-1>', lambda _: entry.focus_force())
    ask_row = tk.Frame(root, bg='#4a3413', padx=9, pady=6)
    ask_row.columnconfigure(0, weight=1)
    ask_text = tk.Label(ask_row, bg='#4a3413', fg='#ffe6b8', font=('Microsoft YaHei UI', 10), anchor='w',
                        justify='left', wraplength=430)
    ask_text.grid(row=0, column=0, sticky='we')
    tk.Button(ask_row, text='允许', bg='#2f7d4f', command=lambda: answer(True), takefocus=False,
              **button).grid(row=0, column=1, padx=7)
    tk.Button(ask_row, text='取消', bg='#8a3040', command=lambda: answer(False), takefocus=False,
              **button).grid(row=0, column=2)
    info = tk.Label(root, bg=widget['bg'], font=('Microsoft YaHei UI', 9), cursor='fleur', anchor='w',
                    justify='left', wraplength=620)
    info.grid(row=3, column=0, columnspan=7, sticky='we', pady=(5, 0))
    note = tk.Label(root, text='开麦或执行任务时会读取屏幕，并把文字和截图发给所选模型 · 连按两次 Esc 全部停止',
                    bg=widget['bg'], fg='#8fa0b7', font=('Microsoft YaHei UI', 8), cursor='fleur')
    note.grid(row=4, column=0, columnspan=7, sticky='w')
    anchor = [0, 0]

    def grab(e):
        anchor[:] = (e.x_root - root.winfo_x(), e.y_root - root.winfo_y())

    def drag(e):
        x = max(0, min(e.x_root - anchor[0], root.winfo_screenwidth() - root.winfo_width()))
        y = max(0, min(e.y_root - anchor[1], root.winfo_screenheight() - root.winfo_height()))
        root.geometry(f'+{x}+{y}')

    for handle in (title, status, note, info):
        handle.bind('<ButtonPress-1>', grab)
        handle.bind('<B1-Motion>', drag)
    root.protocol('WM_DELETE_WINDOW', lambda: state.command('close'))
    status.configure(text=labels['paused'])
    update_view()
    root.update_idletasks()
    x = max(0, (root.winfo_screenwidth() - root.winfo_reqwidth()) // 2)
    y = max(0, root.winfo_screenheight() - root.winfo_reqheight() - 100)
    root.geometry(f'+{x}+{y}')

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

    root.deiconify()
    root.update_idletasks()
    try:
        from annotations import exclude_from_capture, toplevel_handle
        exclude_from_capture(toplevel_handle(root))  # the model never sees or clicks its own controls
    except Exception:
        pass
    render('paused')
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
