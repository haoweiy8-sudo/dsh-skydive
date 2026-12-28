"""Clicks on the real taskbar with a scripted model. No model is called and no picture leaves this computer.

Apps of the user are only matched with their windows, never pressed. Pressed are a Calculator, a Notepad and the
Microsoft Store that this test opens itself, and the system buttons. Run: python -B test/live_taskbar.py
"""
from ctypes import wintypes
import os
import re
import tempfile
import time

import live_lab as lab
from live_lab import SCREEN, Script, Session, Settings, bg, guard, model_point, told, user32, window
import bar
import targets
import taskbar

ROUNDS = 3
user32.FindWindowW.restype = wintypes.HWND
TRAY = int(user32.FindWindowW('Shell_TrayWnd', None))
rows = []


def check(title, ok, detail=''):
    rows.append(bool(ok))
    print('PASS' if ok else 'FAIL', title, detail, flush=True)


def raw_buttons():
    uia = bg._Uia.client()
    found = uia.ElementFromHandle(TRAY).FindAll(4, uia.CreatePropertyCondition(30003, 50000))
    return [found.GetElement(i) for i in range(found.Length)]


def button(part):
    return next((c for c in SCREEN.controls(TRAY) if part in c.ident or c.name.startswith(part)), None)


def iconic(hwnd): return bool(user32.IsIconic(wintypes.HWND(hwnd)))


def click(session, script, name, x, y):
    script.replies, script.asked = ['click %d %d "%s"\n' % (*model_point(x, y), name), 'done "好"\n'], []
    session.ask('点任务栏', limit=20)
    answer = ' '.join(told(script))
    return answer if answer else f'NO ANSWER {session.notices}'


def matching():
    """Every app button: name, window and both kinds of aiming. Nothing is pressed."""
    apps = [c for c in SCREEN.controls(TRAY) if taskbar.is_app(c.ident)]
    raw = {e.CurrentAutomationId: e.CurrentName for e in raw_buttons()}
    for i, item in enumerate(apps):
        running = re.search(r' - (\d+) ', raw.get(item.ident, ''))
        windows = SCREEN.taskbar.app_windows(item.ident[6:].strip(), item.name)
        beside = apps[i - 1] if i else apps[1]
        here, there = targets.aim(SCREEN, item.name, item.x, item.y), targets.aim(SCREEN, item.name, beside.x, beside.y)
        ok = bool(windows) == bool(running) and not here.moved and (there.control.x, there.moved) == (item.x, True)
        check(f'核对「{item.name}」', ok, f'窗口 {len(windows)} 个，任务栏显示 {running[1] if running else 0} 个')


def order():
    return [bg._class_name(w[0])[:22] + ('*' if bg._exstyle(w[0]) & 8 else '')
            for w in SCREEN.taskbar._windows() if not iconic(w[0])][:4]


def own_app(session, script, title, hwnd, other):
    """Bring a window this test opened to the front from behind, from minimised, and leave it alone when in front."""
    part = taskbar.app_name(next(e.CurrentName for e in raw_buttons() if taskbar.is_app(e.CurrentAutomationId)
                                 and hwnd in SCREEN.taskbar.app_windows(e.CurrentAutomationId[6:].strip(),
            e.CurrentName)))
    for n in range(ROUNDS):
        SCREEN.taskbar.raise_window(other)
        front = bg._root(bg.foreground_window()) == other
        behind = front and not SCREEN.taskbar.in_front(hwnd)
        spot = button(part)
        note = click(session, script, part, spot.x, spot.y)
        check(f'{title} 在后面 {n + 1}{"" if behind else "（没能先放到后面）"}',
              behind and SCREEN.taskbar.in_front(hwnd) and 'to the front' in note, f'{note[-200:]} {order()}')
        user32.ShowWindow(wintypes.HWND(hwnd), 6)
        time.sleep(0.5)
        was = iconic(hwnd)
        spot = button(part)
        note = click(session, script, part, spot.x + (n - 1) * 45, spot.y)  # also a little beside the icon
        check(f'{title} 最小化 {n + 1}', was and not iconic(hwnd) and SCREEN.taskbar.in_front(hwnd)
              and 'to the front' in note, note[-200:])
        note = click(session, script, part, spot.x, spot.y)
        check(f'{title} 已在前面 {n + 1}', not iconic(hwnd) and SCREEN.taskbar.in_front(hwnd)
              and 'already in front' in note, note[-200:])


def shell_windows():
    out = set()

    def each(hwnd, _):
        hwnd = int(hwnd or 0)
        if user32.IsWindowVisible(wintypes.HWND(hwnd)) and not bg._cloaked(hwnd):
            out.add(hwnd)
        return True
    bg._EnumWindows(bg.WNDENUMPROC(each), 0)
    return out


def system(session, script, name, away):
    """Press a system button while an ordinary window has the keyboard, and see its panel appear."""
    end = time.time() + 4
    while bar.shell_panel() and time.time() < end:
        SCREEN.taskbar.raise_window(away)
        time.sleep(0.3)
    time.sleep(0.4)
    spot, before, clean = button(name), shell_windows(), not bar.shell_panel()
    if spot is None:
        return check(f'系统按钮「{name}」', False, 'not found')
    note = click(session, script, name, spot.x, spot.y)
    panel = bar.shell_panel()
    opened = panel or bool(shell_windows() - before)
    check(f'系统按钮「{name}」', clean and opened, f'面板有键盘焦点 {panel}' if opened else f'开始前干净 {clean}；{note[:300]}')
    # With the panel still open, the taskbar has to work for apps too.
    root = bg._root(bg.foreground_window())
    where = bg._class_name(root), os.path.basename(SCREEN.taskbar._process(root)[1])
    app = button('Appid: Microsoft.WindowsCalculator') or button('電卓')
    answer = click(session, script, app.name, app.x, app.y)
    check(f'「{name}」开着时点计算器', SCREEN.taskbar.in_front(away) and 'front' in answer and not bar.shell_panel(),
          f'{where} {answer[-160:]} {order()}')


def own_escape(name):
    """The Esc that closes a panel must not count as the user's Esc, which stops the task."""
    import asyncio
    seen = []

    async def run():
        monitor = lab.voice.watch_escape(lambda: seen.append('stop'), single=lambda: True)
        await asyncio.sleep(0.3)
        await asyncio.to_thread(SCREEN.press_taskbar, button(name))
        await asyncio.sleep(0.5)
        panel = lambda: bg._class_name(bg._root(bg.foreground_window())) in taskbar.PANELS[:-1]
        opened = panel()
        await asyncio.to_thread(SCREEN.taskbar.leave_panel)
        await asyncio.sleep(0.4)
        closed, early = not panel(), list(seen)
        for up in (0, 2):  # the same key without the mark, as the user would press it
            user32.keybd_event(0x1B, 1, up, 0)
            await asyncio.sleep(0.06)
        await asyncio.sleep(0.3)
        monitor.stop()
        return opened, closed, early
    opened, closed, early = asyncio.run(run())
    check(f'收起「{name}」的 Esc 不会停止任务', opened and closed and not early, f'{opened} {closed} {early}')
    check('用户按的 Esc 仍然有效', seen == ['stop'], str(seen))


def main():
    assert guard.prepare_names()
    os.environ.setdefault('DSH_SKYDIVE_HOME', tempfile.mkdtemp(prefix='skydive-home-'))
    lab.wait_idle(8)
    if not user32.IsWindowVisible(bg._root(bg.foreground_window())):
        # A closed quick settings panel still holds the keyboard and Windows lets nobody take it; opening Start frees
        # it.
        SCREEN.press_taskbar(button('开始'))
        time.sleep(0.5)
        SCREEN.taskbar.leave_panel()
    front, script = next((w[0] for w in SCREEN.taskbar._windows() if not iconic(w[0]) and not bg._exstyle(w[0]) & 8),
                         0), Script()
    session = Session(Settings(memory=False, actionSpeed='fast', yieldToUser=False), script)
    calc = note = store = 0
    try:
        matching()
        if lab.calc_window():
            raise RuntimeError('the calculator is already open; it stays untouched')
        os.startfile('calc.exe')
        calc = window(lambda r, t: t in lab.CALC and bg._class_name(r) == 'ApplicationFrameWindow')
        note = lab.Notepad()
        user32.SetWindowPos(note.hwnd, -2, 0, 0, 0, 0, 0x0013)
        time.sleep(1)
        own_app(session, script, '计算器', calc, note.hwnd)
        own_app(session, script, '记事本', note.hwnd, calc)
        entry = button('Appid: Microsoft.WindowsStore')
        if entry and not SCREEN.taskbar.app_windows(entry.ident[6:].strip(), entry.name):
            told_ = click(session, script, entry.name, entry.x, entry.y)
            end = time.time() + 6
            while not store and time.time() < end:
                store = next(iter(SCREEN.taskbar.app_windows(entry.ident[6:].strip(), entry.name)), 0)
                time.sleep(0.2)
            check('启动没在运行的 Microsoft Store', store, told_[-90:])
        for name in ('开始', '搜索', '任务视图', '显示隐藏的图标', '音量', '时钟'):
            system(session, script, name, calc)
        own_escape('搜索')
        SCREEN.taskbar.raise_window(calc)
        time.sleep(0.6)
        spot = button('开始')
        script.replies, script.asked = ['right_click %d %d "开始"\n' % model_point(spot.x, spot.y), 'done "好"\n'], []
        session.ask('点任务栏', limit=20)
        answer = ' '.join(told(script))
        check('右键会说明做不到', 'only a plain click works' in answer, '' if 'only a plain' in answer else answer[:300])
    finally:
        session.close()
        for hwnd in (calc, store):
            if hwnd:
                bg._PostMessageW(hwnd, bg.WM_CLOSE, 0, 0)
        if note:
            note.close()
        SCREEN.taskbar.leave_panel()  # leave nothing of this test open
        if front and bg._IsWindow(front):
            SCREEN.taskbar.raise_window(front)
    print(f'{sum(rows)}/{len(rows)}', 'RESULT', 'PASS' if rows and all(rows) else 'FAIL', flush=True)
    os._exit(0 if rows and all(rows) else 1)


if __name__ == '__main__':
    main()