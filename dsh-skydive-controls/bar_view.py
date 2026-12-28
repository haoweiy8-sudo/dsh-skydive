"""What the floating bar looks like. It knows nothing about sessions: ``bar.py`` tells it what to show.

Normally it is only a small pill: the mark, one line to write in and the microphone. Everything else appears under that
line when it is needed: a question, a problem, or the drawer that a click on the mark opens.
"""
import ctypes
import time
import tkinter as tk

from bubble import TASKBAR
from skin import Card, FAMILY, Meter, Pill

SMALL, WIDE, RADIUS = 300, 430, 23  # widths of the pill alone and with something under it; half its height
PRIVACY = '开麦或执行任务时会读取屏幕，并把文字和截图发给所选模型\n连按两次 Esc 全部停止'
PLACEHOLDER = '控制电脑'
NOTE_S = 6  # seconds that a passing remark stays
# tone: (background, line)
DRESS = {'busy': ('work_bg', 'work_line'), 'ok': ('hear_bg', 'hear_line')}


def letter_down():
    """An input method draws its letters where the placeholder is, and Tk does not hear of these keys."""
    state = ctypes.windll.user32.GetAsyncKeyState
    return any(state(key) & 0x8000 for key in (*range(0x30, 0x5B), 0xE5))


class BarView:
    def __init__(self, root, skin, *, mic, stop, takeover, settings, close, send, answer, moved=None,
                 typing=letter_down):
        self.root, self.skin, self._moved, self._typing = root, skin, moved, typing
        self._shown = {}
        self._fill = 'pill'
        self._hint = self._status = ('', 'soft')
        self._read = self._note = None   # a problem the user has put away; a passing remark and when it ends
        self._silent = False             # the placeholder stays away until the box is used up or left
        self.open = False                # the drawer
        px, bg = skin.px, skin['pill']
        self.panel = Card(root, skin, 'pill', radius=RADIUS, padx=7, pady=7, back=skin['line'])
        self.panel.pack(fill='both', expand=True)
        body = self.body = self.panel.inner
        body.columnconfigure(0, weight=1, minsize=px(SMALL - 14))

        line = tk.Frame(body, bg=bg)
        line.grid(row=0, column=0, sticky='we')
        line.columnconfigure(1, weight=1)
        self.badge = tk.Label(line, bg=bg, bd=0, cursor='hand2')
        self.badge.grid(row=0, column=0, padx=(px(3), 0), pady=px(3))
        self.entry = tk.Entry(line, width=6, bg=bg, fg=skin['text'], insertbackground=skin['text'], relief='flat', bd=0,
                              highlightthickness=0, selectbackground=skin['accent'], selectforeground='#ffffff',
                              font=skin.font(11))
        self.entry.grid(row=0, column=1, sticky='we', padx=(px(9), px(6)))
        self.placeholder = tk.Label(line, text=PLACEHOLDER, bg=bg, fg=skin['soft'], font=skin.font(11), cursor='xterm',
                                    bd=0, padx=0, pady=0)
        self.mic = Pill(line, skin, mic, icon='mic', kind='ghost', height=32, size=11, tip='开麦')
        self.mic.grid(row=0, column=2)
        self.go = Pill(line, skin, send, icon='send', kind='go', height=32, tip='发送（回车）')
        self.halt = Pill(line, skin, stop, icon='square', kind='halt', height=32, size=7, tip='停止当前任务')
        for event in ('<Return>', '<KP_Enter>'):
            self.entry.bind(event, lambda _: (send(), 'break')[1])

        self.ask = Card(body, skin, 'warn_bg', 'warn_line', radius=16, padx=13, pady=10)
        asked = self.ask.inner
        asked.columnconfigure(1, weight=1)
        self.sign = tk.Label(asked, text='\ue7ba', bg=skin['warn_bg'], fg=skin['warn'], font=skin.font(12, icon=True))
        self.sign.grid(row=0, column=0, padx=(0, px(9)), sticky='n')
        self.question = tk.Label(asked, bg=skin['warn_bg'], fg=skin['text'], font=skin.font(9), anchor='w',
                                 justify='left',
                                 wraplength=px(WIDE - 85))
        self.question.grid(row=0, column=1, columnspan=3, sticky='we')
        self.yes = Pill(asked, skin, lambda: answer(True), '允许', kind='accent', height=30, pad=18, size=9)
        self.yes.grid(row=1, column=2, padx=(0, px(6)), pady=(px(8), 0))
        self.no = Pill(asked, skin, lambda: answer(False), '取消', kind='raised', height=30, pad=18, size=9)
        self.no.grid(row=1, column=3, pady=(px(8), 0))

        self.info = tk.Label(body, bg=bg, font=skin.font(9), anchor='w', justify='left', wraplength=px(WIDE - 40))
        self.meter = Meter(body, skin, WIDE - 40)
        self.drawer = tk.Frame(body, bg=bg)
        self.drawer.columnconfigure(1, weight=1)
        self.privacy = tk.Label(self.drawer, text=PRIVACY, bg=bg, fg=skin['soft'], font=(FAMILY, 8), anchor='w',
                                justify='left',
                                wraplength=px(WIDE - 40))
        self.privacy.grid(row=0, column=0, columnspan=4, sticky='we', padx=px(7))
        self.takeover = Pill(self.drawer, skin, takeover, '接管一次', kind='raised', height=30, pad=14, size=9,
                             tip='后台控件不支持时，手动选一次目标聊天框')
        self.takeover.grid(row=1, column=0, sticky='w', padx=(px(3), 0), pady=(px(8), px(2)))
        self.gear = Pill(self.drawer, skin, lambda: (self.toggle(False), settings()), '设置', 'settings', 'raised',
                         height=30, pad=14, size=9)
        self.gear.grid(row=1, column=2, padx=px(6), pady=(px(8), px(2)))
        self.shut = Pill(self.drawer, skin, close, '关闭', 'close', 'raised', height=30, pad=14, size=9)
        self.shut.grid(row=1, column=3, padx=(0, px(3)), pady=(px(8), px(2)))

        self._plain = (body, line, self.badge, self.entry, self.placeholder, self.mic, self.go, self.halt, self.info,
                       self.meter,
                       self.drawer, self.privacy, self.takeover, self.gear, self.shut)
        self._anchor = (0, 0)
        self._middle = self._home = None  # where the user wants it: the middle of the bar and its upper edge
        self._room = 0
        self._held = self._pulled = False
        for handle in (self.panel.picture, body, line, self.info, self.drawer, self.privacy, self.badge,
                       self.placeholder, self.entry):
            handle.bind('<ButtonPress-1>', self._grab, add='+')
            handle.bind('<B1-Motion>', self._drag, add='+')
            handle.bind('<ButtonRelease-1>', self._drop, add='+')
            handle.bind('<ButtonRelease-3>', lambda _: self.toggle(), add='+')
        self.badge.configure(image=skin.badge(px(26), bg))
        self.placeholder_on(True)

    def _changed(self, name, value):
        """The bar is refreshed about 28 times a second; only real changes reach Tk."""
        if self._shown.get(name) == value:
            return False
        self._shown[name] = value
        return True

    def _place(self, name, widget, wanted, **where):
        if self._changed(name, bool(wanted)):
            widget.grid(**where) if wanted else widget.grid_remove()

    # -- what bar.py says ---------------------------------------------------------------------
    def show_status(self, text, tone):
        """The colour of the pill says it at a glance, the line in the empty box in words."""
        self._status = text, tone
        if self._changed('status', (text, tone)):
            self.placeholder.configure(text=PLACEHOLDER if tone == 'bad' else text)
            fill, line = DRESS.get(tone, ('pill', 'line'))
            if fill != self._fill:
                self._fill = fill
                self.panel.dress(fill, line)
                for part in self._plain:
                    part.configure(bg=self.skin[fill])
                    if isinstance(part, Pill):
                        part._draw()
                self.ask.behind(self.skin[fill])
                self.badge.configure(image=self.skin.badge(self.skin.px(26), self.skin[fill]))
                self.skin.shade(self.skin[fill], self.skin[line])
            self._tell()

    def show_hint(self, text, tone):
        """``warn`` is always visible, ``note`` for a moment, anything else only in the drawer."""
        if self._changed('hint', (text, tone)):
            self._hint = text, tone
            self._note = time.monotonic() + NOTE_S if tone == 'note' else None
            self._tell()

    def _tell(self):
        """The words under the line, if there is anything to say."""
        text, tone = self._hint
        if tone != 'warn' and self._status[1] == 'bad':
            text, tone = self._status
        urgent = tone in ('warn', 'bad') and text != self._read
        if self._read is not None and text != self._read:
            self._read = None
        if self._changed('info', (text, tone)):
            self.info.configure(text=text, fg=self.skin['soft' if tone == 'note' else tone])
        px = self.skin.px
        self._place('told', self.info, urgent or self._note or self.open, row=2, column=0, sticky='we', padx=px(7),
                    pady=(px(7), px(3)))
        self._fit()

    def show_buttons(self, *, working, mic_on, mic_text, mic_enabled, armed, can_take_over):
        self.mic.show(kind='live' if mic_on else 'ghost', enabled=mic_enabled)
        self.mic.tip.text = mic_text
        self.takeover.show(text='取消接管' if armed else '接管一次', kind='danger' if armed else 'raised',
                           enabled=can_take_over)
        self._place('halt', self.halt, working, row=0, column=4, padx=(self.skin.px(4), 0))

    def show_work(self, working, part):
        """How much of the limit is used; only in the drawer and only while a task runs."""
        px = self.skin.px
        self._place('meter', self.meter, working and self.open, row=3, column=0, pady=(px(5), px(7)))
        if working and self.open:
            self.meter.show(part, time.monotonic())

    def show_question(self, text, yes='允许', no='取消', calm=False):
        """None hides the question. True means that it has just appeared. ``calm`` is for good news."""
        if text is not None and self._changed('calm', calm):
            fill, line, ink = ('ok_bg', 'ok_hover', 'ok') if calm else ('warn_bg', 'warn_line', 'warn')
            self.ask.dress(fill, line)
            for part in (self.sign, self.question, self.yes, self.no):
                part.configure(bg=self.skin[fill])
            self.sign.configure(text='\ue73e' if calm else '\ue7ba', fg=self.skin[ink])
            self.yes._draw(), self.no._draw()
        self.yes.show(text=yes), self.no.show(text=no, kind='raised')
        if not self._changed('question', text):
            return False
        new = text is not None and not self._shown.get('asked')
        if text is not None:
            self.question.configure(text=text)
        self._place('asked', self.ask, text is not None, row=1, column=0, sticky='we',
                    pady=(self.skin.px(8), self.skin.px(2)))
        self._fit()
        return new

    def toggle(self, wanted=None):
        """Open or close the drawer. A click on the mark also puts away a problem that has been read."""
        wanted = not self.open if wanted is None else wanted
        text, tone = self._hint if self._hint[1] == 'warn' or self._status[1] != 'bad' else self._status
        if not wanted and tone in ('warn', 'bad'):
            self._read = text
        self.open = wanted
        self._place('drawer', self.drawer, wanted, row=4, column=0, sticky='we')
        if not wanted:
            self._place('meter', self.meter, False)
        self._tell()

    # -- small things that move by themselves ---------------------------------------------------
    def placeholder_on(self, wanted):
        if self._changed('placeholder', wanted):
            if wanted:
                self.placeholder.place(in_=self.entry, x=self.skin.px(1), rely=.5, anchor='w')
            else:
                self.placeholder.place_forget()

    def refresh(self):
        text, focused = self.entry.get(), self.root.focus_displayof() is self.entry
        if text or not focused:
            self._silent = False
        elif not self._silent and self._typing():
            self._silent = True
        self.placeholder_on(not text and not self._silent)
        self._place('go', self.go, text.strip(), row=0, column=3, padx=(self.skin.px(4), 0))
        if self._note and time.monotonic() > self._note:
            self._note = None
            self._tell()

    # -- place ------------------------------------------------------------------------------------
    def _fit(self):
        """Small by itself, wider when there is something to read; the middle stays where it is."""
        big = any(self._shown.get(name) for name in ('told', 'asked', 'drawer'))
        if self._changed('big', big):
            self.body.columnconfigure(0, minsize=self.skin.px((WIDE if big else SMALL) - 14))
        self.settle(self._room, at_once=True)

    def place(self, at=None):
        """``at``: middle and upper edge that the user chose earlier. Otherwise at the top, like the original."""
        self.root.update_idletasks()
        self._middle, self._home = at or (self.root.winfo_screenwidth() // 2, self.skin.px(12))
        self.settle(0, at_once=True)

    def settle(self, room, at_once=False):
        """Keep the bar on the screen, and leave ``room`` pixels free above the taskbar for the text under it."""
        if self._home is None or self._held:
            return
        root, self._room = self.root, room
        if at_once:
            root.update_idletasks()
        width, height = root.winfo_reqwidth(), root.winfo_reqheight()
        lowest = root.winfo_screenheight() - height - (room + self.skin.px(TASKBAR) if room else 0)
        x = max(0, min(self._middle - width // 2, root.winfo_screenwidth() - width))
        now, goal = (root.winfo_x(), root.winfo_y()), (x, max(0, min(self._home, lowest)))
        if now != goal:
            far = goal[1] - now[1]
            root.geometry(f'+{x}+{goal[1] if at_once or abs(far) < 4 else now[1] + round(far * .4)}')

    def _grab(self, event):
        self._held, self._pulled = True, False
        self._anchor = (event.x_root, event.y_root, self.root.winfo_x(), self.root.winfo_y())
        if event.widget in (self.entry, self.placeholder):
            self.entry.focus_force()

    def _drag(self, event):
        x0, y0, left, top = self._anchor
        if event.widget is self.entry and self.entry.get():
            return None  # selecting text
        if not self._pulled and max(abs(event.x_root - x0), abs(event.y_root - y0)) < 5:
            return None
        self._pulled = True
        root = self.root
        x = max(0, min(left + event.x_root - x0, root.winfo_screenwidth() - root.winfo_width()))
        y = max(0, min(top + event.y_root - y0, root.winfo_screenheight() - root.winfo_height()))
        self._middle, self._home = x + root.winfo_width() // 2, y
        root.geometry(f'+{x}+{y}')
        return 'break'

    def _drop(self, event):
        self._held = False
        if self._pulled:
            if self._moved:
                self._moved(self._middle, self._home)
        elif event.widget is self.badge:
            self.toggle()
