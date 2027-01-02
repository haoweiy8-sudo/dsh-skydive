"""Whole games of Chinese chess in a real Edge window, started by a sentence as from the bar. The opponent is a script, not a person.

    python live_game.py full [--say 陪我下象棋] [--against easy|random]   one game to its end
    python live_game.py own                                     no board on the screen: Skydive opens its own one
    python live_game.py events                                  moves taken back, window moved, resized, minimised, covered; stop

Free: the model is a script that must never be asked. Uses a browser of its own and closes only that.
"""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import random
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import live_lab  # noqa: E402
from live_lab import SCREEN, Script, Session, bg, place, wait_idle, window  # noqa: E402
import gameplay  # noqa: E402
import voice  # noqa: E402
import xiangqi  # noqa: E402
from settings import Settings  # noqa: E402

EDGE = r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe'
SAID = []


class Notes:
    """What the user would see under the bar."""

    def say(self, text): SAID.append((time.time(), text))

    def doing(self, text): pass

    def __getattr__(self, _): return lambda *a, **k: True


live_lab.Quiet = Notes


class Board:
    """Skydive's own board in a browser of this test. The page reports every position, so that the truth is known."""

    def __init__(self, title='Skydive 象棋'):
        lab, self.seen = self, []
        page = gameplay.OWN_BOARD.read_text('utf-8').replace('<title>Skydive 象棋', f'<title>{title}').replace(
            '<script>', '<script>window.report = () => fetch("/at", {method: "POST", body: JSON.stringify([document.documentElement.dataset.position, '
            '(r => [r.left, r.top, r.width, r.height, devicePixelRatio])(document.getElementById("board").getBoundingClientRect())])}); addEventListener("resize", () => window.report());', 1)

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_): pass

            def do_GET(self):
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.end_headers()
                self.wfile.write(page.encode())

            def do_POST(self):
                position, lab.box = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                if not lab.seen or lab.seen[-1] != position:
                    lab.seen.append(position)
                self.send_response(204)
                self.end_headers()
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.profile = tempfile.TemporaryDirectory(prefix='skydive-game-', ignore_cleanup_errors=True)
        self.process = subprocess.Popen([EDGE, f'--user-data-dir={self.profile.name}', f'--app=http://127.0.0.1:{self.server.server_port}/',
                                         '--no-first-run', '--no-default-browser-check', '--disable-sync', '--window-size=760,820'])
        self.hwnd = window(lambda r, t: title in t and bg._class_name(r) == 'Chrome_WidgetWin_1', 25)
        place(self.hwnd, 60, 40, 900, 980)
        time.sleep(1)

    board = property(lambda self: list(self.seen[-1][:90]))
    side = property(lambda self: xiangqi.RED if self.seen[-1][90] == 'r' else xiangqi.BLACK)

    def press(self, p):
        """Like a person's click: where the page says its board is."""
        uia = bg._Uia.client()
        rect = uia.ElementFromHandle(self.hwnd).FindFirst(4, uia.CreatePropertyCondition(30003, 50030)).CurrentBoundingRectangle
        left, top, wide, high, ratio = self.box
        bg.engine().click(round(rect.left + (left + (p % 9 + .5) * wide / 9) * ratio), round(rect.top + (top + (p // 9 + .5) * high / 10) * ratio))

    def move(self, move):
        wanted = ''.join(xiangqi.after(self.board, move))
        for p in move:
            self.press(p)
            time.sleep(.12)
        end = time.time() + 3
        while self.seen[-1][:90] != wanted and not any(s[:90] == wanted for s in self.seen[-3:]):
            if time.time() > end:
                raise RuntimeError('the move of the script did not land')
            time.sleep(.02)

    def button(self, name):
        item = next(c for c in SCREEN.controls(self.hwnd) if c.name == name)
        bg.engine().click(item.x, item.y)

    def close(self):
        bg._PostMessageW(self.hwnd, bg.WM_CLOSE, 0, 0)
        try:
            self.process.wait(8)
        except subprocess.TimeoutExpired:
            self.process.terminate()  # started above
        self.server.shutdown()
        time.sleep(.4)
        self.profile.cleanup()


def until(test, seconds=20, what=''):
    end = time.time() + seconds
    while not (value := test()):
        if time.time() > end:
            raise RuntimeError(f'not in time: {what}; {[t for _, t in SAID][-4:]}')
        time.sleep(.02)
    return value


def current(lab): return until(lambda: getattr(lab.session, 'game', None), 25, 'the game begins')


def full(lab, sentence, against, out, again=False):
    table = Board()
    rng, rival = random.Random(11), xiangqi.Player('easy', seconds=.3, seed=4)
    try:
        lab.start(sentence)
        game = current(lab)
        began, blunders = time.time(), 0
        while lab.thread.is_alive() and time.time() - began < 900:
            if table.side == game.mine or not xiangqi.legal(table.board, table.side):
                time.sleep(.05)
                continue
            at, side = table.board, table.side
            time.sleep(rng.uniform(.2, .8))
            table.move(rng.choice(xiangqi.legal(at, side)) if against == 'random' else rival.choose(at, side))
        lab.settle(10)
        played = [''.join(board) + ('r' if side == xiangqi.RED else 'b') for board, side, _ in game.history]
        print('局面与棋盘记录一致：', played == table.seen, len(played) - 1, '步；Skydive 走', len(game.times), '步')
        print('从轮到它到落子 秒：中位', round(statistics.median(game.times), 2), '最长', round(max(game.times), 2), '；整局', round(time.time() - began), '秒')
        print('结果：', lab.session.done_text, '| 通知', lab.notices, '| 模型请求', len(lab.script.asked))
        gameplay.Window(SCREEN, table.hwnd).picture().save(out)
        if again:  # the same window, its board still shows the end of the last game
            SAID.clear()
            lab.start('再来一局')
            game = current(lab)
            table.move(rng.choice(xiangqi.legal(table.board, table.side)))
            until(lambda: game.times, 15, 'the answer in the second game')
            print('再来一局：', SAID[0][1], '| 先下了一步，它应了', SAID[-1][1], '| 局面一致', game.board == table.board)
            if not game.board == table.board:
                return False
            lab.session.submit('不下了')
            lab.settle(10)
            return not lab.script.asked and not lab.notices
        return played == table.seen and not lab.script.asked and '赢了' in lab.session.done_text + ''.join(t for _, t in SAID)
    finally:
        table.close()


def own(lab, out):
    """The real way of opening the board, only with a browser profile of this test."""
    profile = tempfile.TemporaryDirectory(prefix='skydive-own-', ignore_cleanup_errors=True)
    real, started = subprocess.Popen, []

    def popen(args, **more):
        if isinstance(args, list) and 'msedge' in str(args[0]):
            started.append(real([*args, f'--user-data-dir={profile.name}', '--no-first-run', '--no-default-browser-check'], **more))
            return started[-1]
        return real(args, **more)
    with patch.object(gameplay.subprocess, 'Popen', popen):
        lab.start('陪我下象棋，我执黑，简单一点')
        try:
            game = current(lab)
            until(lambda: game.times, 20, 'the first move')
            time.sleep(.5)
            gameplay.Window(SCREEN, game.window.root).picture().save(out)
            print('自己打开棋盘：第一步', round(game.times[0], 2), '秒；', [t for _, t in SAID])
            lab.session.submit('不下了')
            took = lab.settle(10)
            print('说「不下了」后', round(took, 2), '秒结束；', [t for _, t in SAID][-1], '| 通知', lab.notices)
            return game.mine == xiangqi.RED and not lab.script.asked and not lab.notices
        finally:
            for root, title in SCREEN.windows():
                if started and bg._pid(root) == started[0].pid and gameplay.OWN_TITLE in title:
                    bg._PostMessageW(root, bg.WM_CLOSE, 0, 0)
            for process in started:
                try:
                    process.wait(8)
                except subprocess.TimeoutExpired:
                    process.terminate()  # started above
            time.sleep(.4)
            profile.cleanup()


def events(lab):
    table, rng, good = Board(), random.Random(2), True

    def check(name, ok, more=''):
        nonlocal good
        good &= bool(ok)
        print('OK  ' if ok else 'FAIL', name, more, flush=True)

    def turn(game, name, seconds=15):
        """The script moves; Skydive has to answer."""
        before = len(game.times)
        table.move(rng.choice(xiangqi.legal(table.board, table.side)))
        began = time.time()
        until(lambda: len(game.times) > before, seconds, name)
        return round(time.time() - began, 2)
    try:
        lab.start('陪我下象棋，简单')
        game = current(lab)
        check('正常一步', True, turn(game, 'plain'))
        plies = len(game.history)
        table.button('悔棋')
        until(lambda: len(game.history) < plies, 5, 'undo')
        check('悔棋后接着下', game.board == table.board, turn(game, 'after undo'))
        place(table.hwnd, 300, 20, 900, 980)
        check('移动窗口', True, turn(game, 'moved'))
        place(table.hwnd, 200, 20, 700, 760)
        time.sleep(.6)
        check('缩小窗口', True, turn(game, 'resized'))
        voice.ctypes.windll.user32.ShowWindow(table.hwnd, 7)  # minimised, without touching the focus
        time.sleep(1.5)
        place(table.hwnd, 200, 20, 900, 980)
        time.sleep(.5)
        check('最小化再恢复', True, turn(game, 'restored'))
        process, box = live_lab.message_box('挡住棋盘', 'SkydiveLab 遮挡', 0)
        try:
            live_lab.user32.SetWindowPos(box, -1, 1250, 700, 300, 200, 0x0010)
            before, said = len(game.times), len(SAID)
            table.move(rng.choice(xiangqi.legal(table.board, table.side)))
            placed = len(table.seen)
            live_lab.user32.SetWindowPos(box, -1, 190, 10, 930, 1000, 0x0010)  # while Skydive thinks
            until(lambda: any('挡住' in t for _, t in SAID[said:]), 6, 'it says that the board is covered')
            time.sleep(3)
            check('轮到它时被挡住：不点，也说明', process.poll() is None and len(game.times) == before and len(table.seen) == placed, SAID[-1][1])  # it may not even have seen the move: a browser that is covered stops painting
        finally:
            process.terminate()
        until(lambda: len(game.times) > before, 10, 'after uncovering')
        check('挪开后自己接着走', True)
        check('局面一致', game.board == table.board)
        lab.session.submit('今天天气怎么样')
        time.sleep(.6)
        check('打字说别的事不会打断', lab.session.game is game and not lab.script.asked, [t for _, t in SAID][-1])
        table.move(rng.choice(xiangqi.legal(table.board, table.side)))
        began = time.time()
        lab.session.stop_task()
        lab.settle(8)
        count = len(table.seen)
        check('点停止', time.time() - began < 2, round(time.time() - began, 2))
        time.sleep(2.5)
        check('停止后不再走棋', len(table.seen) <= count)
        check('没有问模型', not lab.script.asked)
    finally:
        table.close()
    return good


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('mode', choices=('full', 'own', 'events'))
    parser.add_argument('--say', default='陪我下象棋')
    parser.add_argument('--against', default='easy', choices=('easy', 'random'))
    parser.add_argument('--again', action='store_true', help='then ask for one more game')
    parser.add_argument('--idle', type=float, default=20)
    parser.add_argument('--out', default=str(Path(tempfile.gettempdir()) / 'skydive-game.png'))
    args = parser.parse_args()
    os.environ.setdefault('DSH_SKYDIVE_HOME', tempfile.mkdtemp(prefix='skydive-home-'))
    wait_idle(args.idle)
    lab = Session(Settings(memory=False), Script())
    ok = False
    try:
        ok = full(lab, args.say, args.against, args.out, args.again) if args.mode == 'full' else own(lab, args.out) if args.mode == 'own' else events(lab)
    finally:
        if lab.__dict__.get('thread') and lab.thread.is_alive():
            lab.session.stop()
            lab.thread.join(8)
        lab.close()
        print('RESULT', 'PASS' if ok else 'FAIL', flush=True)
    os._exit(0 if ok else 1)
