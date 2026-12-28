"""A new workbook in the real Excel, with a scripted model that writes its actions as the real one did.

Starts Excel processes of its own (/x) and ends only those; an Excel of the user stays as it is. No model is called.
Run: python -B test/live_excel.py
"""
import subprocess
import sys
import time
import winreg
from unittest.mock import patch

import live_lab as lab
from live_lab import SCREEN, Script, Session, Settings, bg, model_point, told
import taskbar

BLANK = '空白工作簿'
rows = []


def main():
    lab.wait_idle()
    exe = winreg.QueryValue(winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\excel.exe')
    bar, script = taskbar.Taskbar(bg), Script()
    session = Session(Settings(memory=False), script)
    process = None

    def mine():
        return [(root, title) for root, title in SCREEN.windows() if bg._pid(root) == process.pid]

    def start():
        nonlocal process
        process = subprocess.Popen([exe, '/x'])
        end = time.time() + 25
        while time.time() < end:
            root = next((r for r, title in mine() if title == 'Excel'), None)  # not the splash window
            tile = root and next((c for c in SCREEN.controls(root) if c.name == BLANK), None)
            if tile:
                bar.raise_window(root)
                time.sleep(.6)
                return model_point(tile.x, tile.y)
            time.sleep(.3)
        raise RuntimeError('the start page of Excel did not appear')

    def check(what, books, *replies, ask='在 Excel 里新建一个工作簿', extra=lambda: True):
        script.replies, script.asked = [*replies, 'done "好"\n'], []
        session.notices.clear()
        took = session.ask(ask, limit=30)
        end = time.time() + 5
        while (count := sum(' - Excel' in title for _, title in mine())) != books and time.time() < end:
            time.sleep(.2)
        ok = count == books and bool(extra())
        rows.append(ok)
        print('PASS' if ok else 'FAIL', what, f'{count} 个工作簿 {took:.1f} 秒', flush=True)
        if not ok:
            print('    ', [t for _, t in mine()], told(script), session.notices, flush=True)

    def stop():
        process.kill()  # started above
        process.wait(5)
        time.sleep(.5)
    try:
        x, y = start()
        line = '{"verb":"click","x":%d,"y":%d,"text":"%s"}\n' % (x, y, BLANK)
        check('开始页点「空白工作簿」，写法和当天一样', 1, line)
        title = next(t for _, t in mine() if ' - Excel' in t)
        check('已有工作簿时按 Ctrl+N', 2, f'hotkey ctrl+n into "{title}"\n')
        stop()
        x, y = start()
        check('点错位置也能找到「空白工作簿」', 1, '{"verb":"click","x":%d,"y":%d,"text":"%s"}\n' % (x + 330, y + 250, BLANK))
        stop()
        start()
        # the start page of the user's own Excel has the same title: leave it out
        windows, own = SCREEN.windows, process.pid
        with patch.object(type(SCREEN), 'windows',
                          lambda self: [w for w in windows() if w[1] != 'Excel' or bg._pid(w[0]) == own]):
            check('开始页按 Ctrl+N', 1, 'hotkey ctrl+n into "Excel"\n')
        stop()
        start()
        check('一直找不到就停下', 0, *[f'click {200 + n} 300 "没有这个 {n}"\n' for n in range(30)],
              extra=lambda: '不再乱点' in str(session.notices) and len(script.asked) < 20)
    finally:
        session.close()
        if process and process.poll() is None:
            process.kill()
    print(f'{sum(rows)}/{len(rows)} RESULT', 'PASS' if rows and all(rows) else 'FAIL')
    return 0 if rows and all(rows) else 1


if __name__ == '__main__':
    sys.exit(main())
