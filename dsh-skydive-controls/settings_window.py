"""The settings window of the Skydive bar. Runs on the Tk thread; only the model list is fetched elsewhere."""
import threading
import tkinter as tk

from settings import changed

ACTION = (('deliberate', '从容'), ('balanced', '均衡'), ('fast', '快速'))
MODEL = (('fast', '最快'), ('standard', '标准'))
MEANING = {'deliberate': '每步停顿，便于看清', 'balanced': '稍作停顿（默认）', 'fast': '几乎不停顿'}, {
    'fast': '画面已确认时跳过复查', 'standard': '完成后多复查一次'}
SWITCHES = (
    ('confirm', '付款、永久删除等重要操作前先问我'),
    ('yieldToUser', '我动鼠标或在别的窗口打字时让出控制'),
    ('early', '我还没说完时，可先打开提到的应用或网站'),
    ('keepFocus', '任务进行时，打字焦点留在浮条，方便随时改要求'),
    ('memory', '在本机记住近期任务和我让它记的事'),
    ('promptBook', '按《提示词大全》自动写任务书和提示词'),
    ('autoClose', '任务全部做完后，自动关闭浮条'),
)
PROBLEMS = {'model': '模型名称不正确', 'hotkey': '快捷键不正确，例如 ctrl+alt+d；留空表示不用',
            'instructions': '自定义指令最多 2000 字', 'usagePause': '用量提醒请填 0 到 1000000 的整数'}


def describe(item):
    """One line in the model list; the id stays first because that is what is stored."""
    note = '' if item.get('ready', True) else ' · 未配置密钥'
    label = item.get('label') or ''
    return item['id'] + (f'  —  {label}' if label and label != item['id'] else '') + note


def model_id(text):
    return text.split('  —  ')[0].split(' · ')[0].strip()


def grouped(items, most=12):
    """(title, items) for the model menu: one flat list while it is short, else one submenu for each provider."""
    if len(items) <= most:
        return [(None, list(items))]
    groups = {}
    for item in items:
        groups.setdefault(item['id'].split('/')[0] if '/' in item['id'] else None, []).append(item)
    return sorted(groups.items(), key=lambda group: group[0] is not None)  # models without a provider come first


class SettingsWindow:
    current = None

    @classmethod
    def show(cls, root, settings, save, memory, skin=None):
        if cls.current is not None:
            cls.current.window.lift()
            cls.current.window.focus_force()
            return cls.current
        cls.current = cls(root, settings, save, memory, skin)
        return cls.current

    def __init__(self, root, settings, save, memory, skin=None, fetch=None):
        from skin import Card, Pill, Segment, Skin, Switch
        skin = self.skin = skin or Skin(root)
        self.settings, self.save, self.memory = settings, save, memory
        self.models = None
        px, bg, ground = skin.px, skin['bg'], skin['field']
        window = self.window = tk.Toplevel(root, bg=bg)
        window.withdraw()
        window.title('DSH Skydive 设置')
        window.attributes('-topmost', True)
        window.resizable(False, False)
        window.protocol('WM_DELETE_WINDOW', self.close)
        window.bind('<Escape>', lambda _: self.close())
        body = tk.Frame(window, bg=bg, padx=px(18), pady=px(14))
        body.pack(fill='both', expand=True)
        body.columnconfigure(0, weight=1, minsize=px(520))

        def section(title):
            tk.Label(body, text=title, bg=bg, fg=skin['faint'], font=skin.font(9), anchor='w').pack(
                fill='x', pady=(0, px(4)), padx=px(4))
            card = Card(body, skin, padx=14, pady=8)
            card.pack(fill='x', pady=(0, px(9)))
            card.inner.columnconfigure(1, weight=1)
            return card.inner

        def label(card, row, text, note=None):
            place = tk.Frame(card, bg=ground)
            place.grid(row=row, column=0, sticky='w', pady=px(2))
            tk.Label(place, text=text, bg=ground, fg=skin['text'], font=skin.font(10), anchor='w').pack(anchor='w')
            if note is not None:
                small = tk.Label(place, text=note, bg=ground, fg=skin['faint'], font=skin.font(8), anchor='w')
                small.pack(anchor='w')
                return small

        def box(card, width, text, extra=None):
            """A rounded one-line input, ``width`` characters wide."""
            frame = Card(card, skin, 'bg', radius=8, padx=9, pady=5)
            line = tk.Entry(frame.inner, width=width, bg=bg, fg=skin['text'], insertbackground=skin['text'],
                            relief='flat', bd=0,
                            highlightthickness=0, selectbackground=skin['accent'], selectforeground='#ffffff',
                            font=skin.font(10))
            line.insert(0, text)
            line.pack(side='left', fill='x', expand=True)
            self._ring(line, frame)
            return frame, line

        card = section('模型')
        frame, self.model = box(card, 20, settings.model)
        frame.grid(row=0, column=0, columnspan=2, sticky='we', pady=(px(4), 0))
        self.menu = self._menu(window)
        self.pick = Pill(frame.inner, skin, self.open_menu, icon='down', kind='ghost', height=22, size=8, focus=True,
                         tip='选择模型')
        self.pick.show(enabled=False)
        self.pick.pack(side='right')
        self.model_note = tk.Label(card, text='正在读取可用模型…', bg=ground, fg=skin['faint'], font=skin.font(8),
                                   anchor='w', justify='left', wraplength=px(480))
        self.model_note.grid(row=1, column=0, columnspan=2, sticky='we', pady=(px(3), 0))

        card = section('速度与提醒')
        self.choices = {}
        for row, (name, title, options, meaning) in enumerate((('actionSpeed', '动作速度', ACTION, MEANING[0]),
                                                              ('modelSpeed', '模型速度', MODEL, MEANING[1]))):
            value = getattr(settings, name)
            small = label(card, row, title, meaning[value])
            choice = Segment(card, skin, options, value,
                             lambda key, small=small, meaning=meaning: small.configure(text=meaning[key]))
            choice.grid(row=row, column=1, sticky='e')
            self.choices[name] = choice
        self.lines = {}
        for row, name, title, note in ((2, 'usagePause', '用量提醒', '单位是千 token，200000 就是 2 亿；到了停下来问我，0 表示不限'),
                                       (3, 'hotkey', '全局快捷键', '留空表示不用')):
            label(card, row, title, note)
            frame, self.lines[name] = box(card, 16, str(getattr(settings, name)))
            frame.grid(row=row, column=1, sticky='e')

        card = section('操作习惯')
        self.switches = {}
        for row, (name, title) in enumerate(SWITCHES):
            label(card, row, title)
            self.switches[name] = Switch(card, skin, getattr(settings, name))
            self.switches[name].grid(row=row, column=1, sticky='e')

        card = section('自定义指令 · 每次任务都会附上')
        self.instructions = tk.Text(card, font=skin.font(10), height=2, width=20, wrap='word', bg=ground,
                                    fg=skin['text'],
                                    insertbackground=skin['text'], relief='flat', bd=0, highlightthickness=0,
                                    selectbackground=skin['accent'], selectforeground='#ffffff')
        self.instructions.insert('1.0', settings.instructions)
        self.instructions.bind('<Tab>', self._leave_text)
        self.instructions.grid(row=0, column=0, columnspan=2, sticky='we')
        self._ring(self.instructions, card.master)

        foot = tk.Frame(body, bg=bg)
        foot.pack(fill='x')
        Pill(foot, skin, self.forget, '清空本机记忆', kind='danger', size=9, focus=True).pack(side='left')
        self.message = tk.Label(foot, bg=bg, fg=skin['bad'], font=skin.font(9), anchor='w', justify='left',
                                wraplength=px(210))
        self.message.pack(side='left', fill='x', expand=True, padx=px(10))
        Pill(foot, skin, self.commit, '保存', kind='accent', pad=20, focus=True).pack(side='right')
        Pill(foot, skin, self.close, '取消', pad=20, focus=True).pack(side='right', padx=px(8))
        window.update_idletasks()
        x = max(0, (window.winfo_screenwidth() - window.winfo_reqwidth()) // 2)
        y = max(0, (window.winfo_screenheight() - window.winfo_reqheight() - px(90)) // 2)  # title bar and taskbar
        window.geometry(f'+{x}+{y}')
        window.deiconify()
        window.update_idletasks()
        skin.frame_window(window)
        try:
            from annotations import exclude_from_capture, toplevel_handle
            exclude_from_capture(toplevel_handle(window))  # like the bar, never part of what the model sees
        except Exception:
            pass
        window.focus_force()
        threading.Thread(target=self._fetch, args=(fetch,), daemon=True).start()
        window.after(120, self._poll)

    @staticmethod
    def _ring(widget, frame):
        """The frame of an input shows where the keyboard is."""
        widget.bind('<FocusIn>', lambda _: frame.line('accent'))
        widget.bind('<FocusOut>', lambda _: frame.line('line'))

    @staticmethod
    def _leave_text(event):
        event.widget.tk_focusNext().focus_set()
        return 'break'

    def _fetch(self, fetch):
        try:
            if fetch is None:
                from voice import fetch_models as fetch
            self.models = fetch()
        except Exception:
            self.models = []

    def _poll(self):
        if self.models is None:
            self.window.after(120, self._poll)
            return
        if not self.models:
            self.model_note.configure(text='读不到模型列表（DSH 或模型服务没有运行）。仍可直接输入模型名称。')
            return
        for title, items in grouped(self.models):
            menu = self.menu if title is None else self._menu(self.menu)
            for item in items:
                menu.add_command(label=describe(item), command=lambda text=describe(item): self.choose(text))
            if title is not None:
                self.menu.add_cascade(label=f'{title}（{len(items)}）', menu=menu)
        self.pick.show(enabled=True)
        waiting = sum(not item.get('ready', True) for item in self.models)
        self.model_note.configure(text=f'共 {len(self.models)} 个可选'
                                  + (f'，其中 {waiting} 个还缺密钥' if waiting else '') + '。新模型在 DSH 的模型桥配置里添加。')

    def _menu(self, parent):
        skin = self.skin
        return tk.Menu(parent, tearoff=0, font=skin.font(9), bg=skin['bg'], fg=skin['text'], bd=0,
                       activebackground=skin['accent'], activeforeground='#ffffff')

    def open_menu(self):
        self.menu.tk_popup(self.pick.winfo_rootx(), self.pick.winfo_rooty() + self.pick.winfo_height())

    def choose(self, text):
        self.model.delete(0, 'end')
        self.model.insert(0, text)

    def values(self):
        result = {name: choice.get() for name, choice in self.choices.items()}
        result.update({name: switch.get() for name, switch in self.switches.items()})
        try:
            usage = int(self.lines['usagePause'].get().strip() or 0)
        except ValueError:
            raise ValueError('usagePause') from None
        result.update(model=model_id(self.model.get()), hotkey=self.lines['hotkey'].get().strip().lower(),
                      usagePause=usage, instructions=self.instructions.get('1.0', 'end').strip())
        return result

    def tell(self, text, tone='bad'):
        self.message.configure(text=text, fg=self.skin[tone])

    def commit(self):
        try:
            self.save(changed(self.settings, **self.values()))
        except ValueError as exc:
            self.tell(PROBLEMS.get(str(exc), '有一项设置不正确'))
        except OSError:
            self.tell('设置文件写不进去，没有保存')
        else:
            self.close()

    def forget(self):
        try:
            self.memory.reset()
            self.tell('本机记忆已清空', 'ok')
        except OSError:
            self.tell('记忆文件删不掉，请稍后再试')

    def close(self):
        type(self).current = None
        self.window.destroy()
