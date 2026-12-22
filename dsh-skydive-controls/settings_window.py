"""The settings window of the Skydive bar. Runs on the Tk thread; only the model list is fetched elsewhere."""
import threading

from settings import changed

ACTION = (('deliberate', '从容（每步停顿，便于看清）'), ('balanced', '均衡（默认）'), ('fast', '快速'))
MODEL = (('fast', '最快（画面已确认时跳过复查）'), ('standard', '标准（完成后多复查一次）'))
SWITCHES = (
    ('confirm', '发送、删除、付款等操作前先问我'),
    ('yieldToUser', '我动鼠标或在别的窗口打字时让出控制'),
    ('early', '我还没说完时，可先打开提到的应用或网站'),
    ('keepFocus', '任务进行时，打字焦点留在浮条，方便随时改要求'),
    ('memory', '在本机记住近期任务和我让它记的事'),
)
PROBLEMS = {'model': '模型名称不正确', 'hotkey': '快捷键不正确，例如 ctrl+alt+d；留空表示不用',
            'instructions': '自定义指令最多 2000 字', 'usagePause': '用量提醒请填 0 到 100000 的整数'}


def describe(item):
    """One line in the model list; the id stays first because that is what is stored."""
    note = '' if item.get('ready', True) else ' · 未配置密钥'
    label = item.get('label') or ''
    return item['id'] + (f'  —  {label}' if label and label != item['id'] else '') + note


def model_id(text):
    return text.split('  —  ')[0].split(' · ')[0].strip()


class SettingsWindow:
    current = None

    @classmethod
    def show(cls, root, settings, save, memory):
        if cls.current is not None:
            cls.current.window.lift()
            cls.current.window.focus_force()
            return cls.current
        cls.current = cls(root, settings, save, memory)
        return cls.current

    def __init__(self, root, settings, save, memory, fetch=None):
        import tkinter as tk
        from tkinter import ttk
        self.settings, self.save, self.memory = settings, save, memory
        self.models = None
        window = self.window = tk.Toplevel(root)
        window.title('DSH Skydive 设置')
        window.attributes('-topmost', True)
        window.resizable(False, False)
        window.protocol('WM_DELETE_WINDOW', self.close)
        window.bind('<Escape>', lambda _: self.close())
        body = tk.Frame(window, padx=18, pady=14)
        body.pack(fill='both', expand=True)
        body.columnconfigure(1, weight=1)
        font = ('Microsoft YaHei UI', 10)
        row = 0

        def label(text):
            tk.Label(body, text=text, font=font, anchor='w').grid(row=row, column=0, sticky='nw', pady=5, padx=(0, 14))

        label('模型')
        self.model = ttk.Combobox(body, font=font, width=46, values=[settings.model])
        self.model.set(settings.model)
        self.model.grid(row=row, column=1, sticky='we', pady=5)
        row += 1
        self.model_note = tk.Label(body, text='正在读取可用模型…', font=('Microsoft YaHei UI', 9), fg='#5b6675',
                                   anchor='w', justify='left', wraplength=440)
        self.model_note.grid(row=row, column=1, sticky='we')
        row += 1
        self.choices = {}
        for name, title, options in (('actionSpeed', '动作速度', ACTION), ('modelSpeed', '模型速度', MODEL)):
            label(title)
            box = ttk.Combobox(body, font=font, state='readonly', values=[text for _, text in options])
            box.current([key for key, _ in options].index(getattr(settings, name)))
            box.grid(row=row, column=1, sticky='we', pady=5)
            self.choices[name] = (box, options)
            row += 1
        self.lines = {}
        for name, title in (('hotkey', '全局快捷键'), ('usagePause', '用量提醒（千 token）')):
            label(title)
            line = tk.Entry(body, font=font)
            line.insert(0, str(getattr(settings, name)))
            line.grid(row=row, column=1, sticky='we', pady=5, ipady=2)
            self.lines[name] = line
            row += 1
        label('自定义指令')
        self.instructions = tk.Text(body, font=font, height=5, width=46, wrap='word')
        self.instructions.insert('1.0', settings.instructions)
        self.instructions.grid(row=row, column=1, sticky='we', pady=5)
        row += 1
        self.switches = {}
        for name, title in SWITCHES:
            value = tk.BooleanVar(window, getattr(settings, name))
            tk.Checkbutton(body, text=title, variable=value, font=font, anchor='w').grid(
                row=row, column=1, sticky='w')
            self.switches[name] = value
            row += 1
        self.message = tk.Label(body, font=font, fg='#b3261e', anchor='w', justify='left', wraplength=440)
        self.message.grid(row=row, column=0, columnspan=2, sticky='we', pady=(6, 0))
        row += 1
        bar = tk.Frame(body)
        bar.grid(row=row, column=0, columnspan=2, sticky='we', pady=(8, 0))
        tk.Button(bar, text='清空本机记忆', font=font, command=self.forget).pack(side='left')
        tk.Button(bar, text='保存', font=font, width=9, command=self.commit).pack(side='right')
        tk.Button(bar, text='取消', font=font, width=9, command=self.close).pack(side='right', padx=8)
        window.update_idletasks()
        x = max(0, (window.winfo_screenwidth() - window.winfo_reqwidth()) // 2)
        y = max(0, (window.winfo_screenheight() - window.winfo_reqheight()) // 3)
        window.geometry(f'+{x}+{y}')
        window.focus_force()
        threading.Thread(target=self._fetch, args=(fetch,), daemon=True).start()
        window.after(120, self._poll)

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
        self.model.configure(values=[describe(item) for item in self.models])
        waiting = sum(not item.get('ready', True) for item in self.models)
        self.model_note.configure(text=f'共 {len(self.models)} 个可选'
                                  + (f'，其中 {waiting} 个还缺密钥' if waiting else '') + '。新模型在 DSH 的模型桥配置里添加。')

    def values(self):
        result = {name: options[box.current()][0] for name, (box, options) in self.choices.items()}
        result.update({name: value.get() for name, value in self.switches.items()})
        try:
            usage = int(self.lines['usagePause'].get().strip() or 0)
        except ValueError:
            raise ValueError('usagePause') from None
        result.update(model=model_id(self.model.get()), hotkey=self.lines['hotkey'].get().strip().lower(),
                      usagePause=usage, instructions=self.instructions.get('1.0', 'end').strip())
        return result

    def commit(self):
        try:
            self.save(changed(self.settings, **self.values()))
        except ValueError as exc:
            self.message.configure(text=PROBLEMS.get(str(exc), '有一项设置不正确'))
        except OSError:
            self.message.configure(text='设置文件写不进去，没有保存')
        else:
            self.close()

    def forget(self):
        try:
            self.memory.reset()
            self.message.configure(text='本机记忆已清空')
        except OSError:
            self.message.configure(text='记忆文件删不掉，请稍后再试')

    def close(self):
        type(self).current = None
        self.window.destroy()
