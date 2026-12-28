"""Pictures of the bar and the settings window in every state, light and dark, for checking the look.

Run: python -B test/look.py OUT_FOLDER. Shows each window for a moment; no session, microphone or model is used.
"""
import ctypes
from pathlib import Path
import sys
import time
import tkinter as tk

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent)]
if __name__ == '__main__':
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))

from PIL import Image, ImageGrab

import annotations
from bar_view import BarView, RADIUS
from settings import Settings
from settings_window import SettingsWindow
from skin import Skin

WAIT = '控制电脑'
HINT = '打字按回车发送，或开麦说话\n说「在 DSH 输入…」只填草稿，「发给…」可提交一次'
WORK = '第 57 轮 · 已用 642.5 万 / 2 亿 token'
STATES = {
    '待命': dict(status=(WAIT, 'idle'), hint=(HINT, 'soft')),
    '写字': dict(status=(WAIT, 'idle'), hint=(HINT, 'soft'), text='把下载里的图片整理好'),
    '菜单': dict(status=(WAIT, 'idle'), hint=(HINT, 'soft'), drawer=True),
    '执行菜单': dict(status=('随时可以改要求', 'busy'), hint=(WORK, 'soft'), working=True, drawer=True),
    '执行空': dict(status=('随时可以改要求', 'busy'), hint=(WORK, 'soft'), working=True),
    '听取': dict(status=('正在听，请说', 'ok'), hint=(HINT, 'soft'), mic_on=True, mic_text='静音', can_take_over=True),
    '执行': dict(status=('随时可以改要求', 'busy'), hint=(WORK, 'soft'), working=True, text='再把日期改成下周三'),
    '确认': dict(status=('执行中', 'busy'), hint=(WORK, 'soft'), working=True, mic_on=True, mic_text='静音',
               question='需要你确认（发送或提交）：发送 · 18 秒后视为取消'),
    '用量': dict(status=('执行中', 'busy'), hint=(WORK, 'soft'), working=True,
               question='需要你确认（用量提醒）：已用约 2 亿 token，到上限停下了。要继续吗？ · 176 秒后视为取消', part=1.0),
    '关闭': dict(status=(WAIT, 'idle'), hint=(HINT, 'soft'), question='都做完了 · 8 秒后关闭自己', answers=('现在关闭', '先不关', True)),
    '出错': dict(status=('模型服务不可用', 'bad'),
               hint=('刚才的语音指令「把下载文件夹里的发票按月份整理好」没有完成。原因：达到本轮最大步数上限。说「继续」可以接着做，也可以补充说明。', 'warn')),
    '接管': dict(status=('正在听取', 'ok'), hint=('3 秒内点击目标 AI 聊天框 · 选取期间不执行指令 · Esc 停止', 'warn'), mic_on=True,
               mic_text='静音', armed=True, can_take_over=True),
}


def nothing(*_):
    pass


def bar(root, skin):
    return BarView(root, skin, mic=nothing, stop=nothing, takeover=nothing, settings=nothing, close=nothing,
                   send=nothing, answer=nothing)


def show(view, status, hint, text='', question=None, working=False, mic_on=False, mic_text='开麦', armed=False,
         can_take_over=False,
         part=.32, answers=('允许', '取消'), drawer=False):
    view._read = None
    view.toggle(drawer)
    view._read = None
    view.show_status(*status)
    view.show_hint(*hint)
    view.show_buttons(working=working, mic_on=mic_on, mic_text=mic_text, mic_enabled=True, armed=armed,
                      can_take_over=can_take_over)
    view.show_question(question, *answers)
    view.show_work(working, part)
    view.entry.delete(0, 'end')
    view.entry.insert(0, text)
    view.refresh()


def picture(window):
    for _ in range(12):
        window.update()
        time.sleep(.02)
    x, y, w, h = window.winfo_rootx(), window.winfo_rooty(), window.winfo_width(), window.winfo_height()
    return ImageGrab.grab((x - 28, y - 28, x + w + 28, y + h + 28))


def main(out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    annotations.exclude_from_capture = lambda hwnd: False  # otherwise the pictures would be empty
    for light in (True, False):
        root = tk.Tk()
        back = tk.Toplevel(root, bg='#c9d3e2' if light else '#0d1016')
        back.overrideredirect(True)
        back.geometry(f'{root.winfo_screenwidth()}x{root.winfo_screenheight()}+0+0')
        root.withdraw()
        root.overrideredirect(True)
        root.attributes('-topmost', True)
        skin = Skin(root, light=light)
        view = bar(root, skin)
        view.place()
        root.deiconify()
        root.update()
        skin.cut_corners(root, RADIUS)
        skin.add_shadow(root, RADIUS)
        shots = []
        for state in STATES.values():
            show(view, **state)
            shots.append(picture(root))
        sheet = Image.new('RGB', (max(s.width for s in shots), sum(s.height for s in shots)))
        top = 0
        for shot in shots:
            sheet.paste(shot, (0, top))
            top += shot.height
        name = 'light' if light else 'dark'
        sheet.save(out / f'bar-{name}.png')
        window = SettingsWindow(root, Settings(instructions='回答尽量简短。'), nothing, None, skin,
                                fetch=lambda: [{'id': 'deepseek-flash', 'label': 'DeepSeek Flash'},
                                               {'id': 'a/b', 'ready': False}])
        time.sleep(.2)
        shot = picture(window.window)
        shot.save(out / f'settings-{name}.png')
        print(name, 'bar', shots[0].size, 'settings', shot.size, 'screen', root.winfo_screenwidth(),
              root.winfo_screenheight())
        root.destroy()


if __name__ == '__main__':
    main(sys.argv[1])
