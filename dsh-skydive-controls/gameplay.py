"""Play a board game with the user, in a window on this PC. So far: Chinese chess.

The game runs here, without the model: read the board from the window, know whose turn it is, think, press the two points,
see that the move has landed, wait for the user. Nothing is taken for granted: each position must follow from the last
one by a legal move (or be an earlier one, after a move was taken back).

Skydive plays its own side against the user. It does not play for the user against strangers: windows that speak of
ranked or online play are refused.
"""
from __future__ import annotations

import asyncio
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import re
import subprocess
import threading
import time

import xiangqi
from xiangqi import BLACK, RED

LOOK_S = .1  # between two looks at the board while nothing moves
SOON_S = .03  # the same while something does
PICK_S, SLOW_PICK_S = .03, .12  # from picking a piece up to putting it down; slower when the board did not react
LANDS_S = 1.6  # a move shows up within this time
TRIES = 4
HANDS_OFF_S = 2.5  # the longest time to wait for the user to let go of the mouse button
STRANGE_S, LOST_S = 4.0, 180.0  # a board that cannot be read: tell the user; give up
IDLE_S = 30 * 60
REPEATS, QUIET_PLIES = 4, 120  # draws
OWN_BOARD = Path(__file__).with_name('xiangqi_board.html')
OWN_TITLE = 'Skydive 象棋'
LEVEL_NAMES = {'easy': '简单', 'normal': '普通', 'hard': '困难'}


class Trouble(ValueError):
    """The game cannot begin or go on. The text is for the user."""


# --- what the user says -------------------------------------------------------------------------

_NOISE = re.compile(r'[\s,，。.!！?？、;；:：~～…「」"“”]+')
_POLITE = r'(?:请|麻烦|你|我们|咱们?|咱俩|来|能不能|可以|能|想|我|要|让我|就|那|现在|帮我|给我|打开|开|吧|和|跟|陪|一起|再|先|玩|下|走|杀|一|两|几|盘|局|把|个|会|一会儿?|棋|吗|嘛|啊|呀|呢|好吗|好不好|行吗|怎么样|用|选|难度|水平|模式|档|的|级别?|换成|点|些|当|是)*'
_GAME = re.compile(rf'{_POLITE}(?:中国)?象棋{_POLITE}')
_AGAIN = re.compile(r'(?:我们?|咱们?|那|好|你|陪我|和我|跟我)*(?:再(?:来|下|玩|开)(?:一|1)?(?:局|盘|把|次)|重新?(?:来|下|开)(?:一|1)?(?:局|盘|把|次)?|不服再来)(?:吧|啊|呀|嘛|棋|象棋|好吗)*')
_LEVELS = (('easy', r'简单|容易|新手|入门|初级|让着我|让让我|放水'), ('hard', r'困难|难一?点|高手|高级|厉害|认真|全力|别让我?|不要让我?'), ('normal', r'普通|正常|中等|中级|一般'))
_RED = r'你(?:先(?:走|下|手|来)?|(?:执|用|拿|是|走|下)?红(?:棋|方)?)|我(?:后(?:走|下|手)|(?:执|用|拿|是|走|下)?黑(?:棋|方)?)'  # Skydive is red
_BLACK = r'我(?:先(?:走|下|手|来)?|(?:执|用|拿|是|走|下)?红(?:棋|方)?)|你(?:后(?:走|下|手)|(?:执|用|拿|是|走|下)?黑(?:棋|方)?)'
_END = re.compile(r'(?:好了?|那|我|先|就|我们?|咱们?|行|算了)*(?:不(?:下|玩|来)了?|认输|投降|(?:结束|退出)(?:游戏|对局|棋局|下棋|象棋|这局|这盘)?|到此为止|到这(?:里|儿)?|算了|我输了|别下了)(?:不下|棋|象棋|了|吧|啊|呀)*')


def _plain(text):
    return _NOISE.sub('', str(text))


def _level(words):
    return next((level for level, pattern in _LEVELS if re.search(pattern, words)), None)


def request(phrase, last=None):
    """The game that a whole sentence asks for, or None. `last`: what the game before was, for "one more"."""
    words = _plain(phrase)
    if len(words) > 40:
        return None
    if last is not None and _AGAIN.fullmatch(words):
        return {**last, 'op': 'play', 'again': True}
    if '象棋' not in words or re.search(r'国际象棋|飞行|怎么|什么|规则|教|查|搜|下载|安装|网|视频', words):
        return None
    level, side = _level(words), 'red' if re.search(_RED, words) else 'black' if re.search(_BLACK, words) else ''
    bare = words
    for pattern in (_RED, _BLACK, *(pattern for _, pattern in _LEVELS)):
        bare = re.sub(pattern, '', bare)
    if not _GAME.fullmatch(bare):
        return None
    return {'op': 'play', 'game': 'xiangqi', 'level': level or 'normal', 'side': side}


# Skydive must not play for somebody against strangers, nor get round the rules of an online game.
_ONLINE = re.compile(r'排位|天梯|段位|积分赛|锦标赛|联赛|匹配(?:中|对手|成功)|在线匹配|快速匹配|网络对战|联网对战|在线对战|在线棋手|实时对局|ranked|matchmaking|tournament|rated game', re.I)


def online(texts):
    """What in this window speaks of play against strangers, or ''."""
    found = next((hit for text in texts if (hit := _ONLINE.search(str(text)))), None)
    return found[0] if found else ''


# --- the window -----------------------------------------------------------------------------------

class Window:
    """Takes pictures of one window, also while something lies over it, and presses points of them."""

    def __init__(self, screen, root):
        self.screen, self.bg, self.root = screen, screen.bg, root
        self.from_screen = not self.bg._awareness(root) and ctypes.windll.user32.GetDpiForSystem() != 96  # Windows enlarges it afterwards

    def _box(self):
        box = self.bg._RECT()
        if not self.bg._GetWindowRect(self.root, ctypes.byref(box)):
            raise Trouble('棋盘窗口关掉了，这局就到这里')
        return box.left, box.top, box.right, box.bottom

    def picture(self):
        """The window as it is now, or None while it is minimised."""
        if not self.bg._IsWindow(self.root):
            raise Trouble('棋盘窗口关掉了，这局就到这里')
        if self.bg._IsIconic(self.root):
            return None
        box = self._box()
        if not self.from_screen:
            got = self._own_picture(box[2] - box[0], box[3] - box[1])
            if got is not None:
                return got
            self.from_screen = True
        from PIL import ImageGrab
        return ImageGrab.grab(box, all_screens=True)

    def _own_picture(self, wide, high):
        """What the window itself draws (PrintWindow); None when it draws nothing that way."""
        from PIL import Image
        user32, gdi = ctypes.WinDLL('user32'), ctypes.WinDLL('gdi32')
        for call, result, args in ((user32.GetWindowDC, wintypes.HDC, (wintypes.HWND,)), (user32.ReleaseDC, ctypes.c_int, (wintypes.HWND, wintypes.HDC)),
                                   (user32.PrintWindow, wintypes.BOOL, (wintypes.HWND, wintypes.HDC, wintypes.UINT)),
                                   (gdi.CreateCompatibleDC, wintypes.HDC, (wintypes.HDC,)), (gdi.DeleteDC, wintypes.BOOL, (wintypes.HDC,)),
                                   (gdi.CreateCompatibleBitmap, wintypes.HBITMAP, (wintypes.HDC, ctypes.c_int, ctypes.c_int)),
                                   (gdi.SelectObject, wintypes.HGDIOBJ, (wintypes.HDC, wintypes.HGDIOBJ)), (gdi.DeleteObject, wintypes.BOOL, (wintypes.HGDIOBJ,)),
                                   (gdi.GetDIBits, ctypes.c_int, (wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT, ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT))):
            call.restype, call.argtypes = result, args
        if wide <= 0 or high <= 0:
            return None
        source = user32.GetWindowDC(self.root)
        if not source:
            return None
        memory = bitmap = None
        try:
            memory, bitmap = gdi.CreateCompatibleDC(source), gdi.CreateCompatibleBitmap(source, wide, high)
            old = gdi.SelectObject(memory, bitmap)
            drawn = user32.PrintWindow(self.root, memory, 2)  # PW_RENDERFULLCONTENT
            gdi.SelectObject(memory, old)
            header = (ctypes.c_byte * 40)()
            ctypes.memmove(header, b''.join(n.to_bytes(size, 'little', signed=True) for n, size in
                                            ((40, 4), (wide, 4), (-high, 4), (1, 2), (32, 2), (0, 4), (0, 4), (0, 4), (0, 4), (0, 4), (0, 4))), 40)
            data = ctypes.create_string_buffer(wide * high * 4)
            if not drawn or gdi.GetDIBits(memory, bitmap, 0, high, data, header, 0) != high:
                return None
            picture = Image.frombuffer('RGB', (wide, high), data, 'raw', 'BGRX', 0, 1)
            return picture if any(high - low > 24 for low, high in picture.getextrema()) else None
        finally:
            if bitmap:
                gdi.DeleteObject(bitmap)
            if memory:
                gdi.DeleteDC(memory)
            user32.ReleaseDC(self.root, source)

    def spot(self, x, y):
        box = self._box()
        return round(box[0] + x), round(box[1] + y)

    def free(self, x, y):
        """Whether a press there reaches this window and not one that lies over it."""
        return self.screen.root_at(*self.spot(x, y)) == self.root

    def press(self, x, y):
        self.bg.engine().click(*self.spot(x, y))


def button_down():
    """Whether the user holds a button of the real mouse. Presses of this program do not count, they never touch it."""
    return any(ctypes.windll.user32.GetAsyncKeyState(key) & 0x8000 for key in (1, 2, 4))


# --- one game ---------------------------------------------------------------------------------------

def _unlike(a, b):
    import numpy as np
    return a is None or a.shape != b.shape or (abs(a.astype(np.int16) - b) > 24).mean() > 2e-4


class Game:
    """One game. `say` and `doing` tell the user, `check` raises when the task was stopped, `calm` waits until the user lets go of the mouse."""

    def __init__(self, window, eye, board, move, mine, level='normal', *, say, doing, check, calm=None, press=None, player=None, held=None):
        self.window, self.eye, self.mine = window, eye, mine
        self.say, self.doing, self.check, self.calm = say, doing, check, calm
        self.press = press or window.press
        self.held = held or (lambda: False)  # whether the user is holding a mouse button, perhaps with a piece on it
        self.player = player or xiangqi.Player(level)
        self.history = [(xiangqi.parse(xiangqi.START), RED, None)]
        if move:
            self.history.append((board, BLACK, move))
        self.stop = threading.Event()  # ends the thinking
        self.wish = None  # what the user said
        self.seen = self.shown = self.size = None
        self.times = []  # from the moment it is Skydive's turn until its move is on the board

    board = property(lambda self: self.history[-1][0])
    side = property(lambda self: self.history[-1][1])

    def hear(self, phrase):
        """A sentence during the game. True when it was for the game."""
        words = _plain(phrase)
        if _END.fullmatch(words):
            self.wish = 'end'
            self.stop.set()
            return True
        level = _level(words)
        if level and len(words) <= 12:
            self.player = xiangqi.Player(level)
            self.say(f'好，从下一步起用「{LEVEL_NAMES[level]}」。')
            return True
        return False

    # -- looking --
    async def look(self):
        """The position on the board once it has come to rest, or None while it moves, is minimised or cannot be read."""
        self.check()
        if self.wish == 'end':
            raise _Over('好，这局就到这里。')
        picture = await asyncio.to_thread(self.window.picture)
        if picture is None:
            self.shown = None
            return None
        import numpy as np
        if picture.size != self.size:
            self.size, self.seen, self.shown = picture.size, None, None
        grid = self.eye.grid
        box = [round(n) for n in (grid.x - .5 * grid.dx, grid.y - .5 * grid.dy, grid.x + 8.5 * grid.dx, grid.y + 9.5 * grid.dy)]
        now = np.asarray(picture.convert('L').crop(box))
        moving, self.shown = _unlike(self.shown, now), now
        if moving:
            self.seen = None
            return None
        if self.seen is None:
            self.seen = await asyncio.to_thread(self._read, picture)
        return self.seen

    def _read(self, picture):
        seen = self.eye.position(picture)
        if self._way(seen) is not None:
            return seen
        import boardeye
        for grid in boardeye.find(picture, self.eye.grid.dx)[:3]:  # the window was resized, or the page scrolled
            eye = self.eye.moved_to(grid)
            other = eye.position(picture)
            if self._way(other) is not None:
                self.eye, self.shown = eye, None
                return other
        return seen

    def _way(self, seen):
        """How this position came about: [] unchanged, [move] played, (move,) played instead of the last one, a number of plies to go back, None unknown."""
        if seen == self.board:
            return []
        move = xiangqi.between(self.board, seen)
        if move and move in xiangqi.legal(self.board, self.side):
            return [move]
        for back in range(len(self.history) - 2, -1, -1):
            if self.history[back][0] == seen:
                return back
        if self.side == self.mine and len(self.history) > 1:  # the user has made another move than the one seen before
            board, side, _ = self.history[-2]
            move = xiangqi.between(board, seen)
            if move and move in xiangqi.legal(board, side):
                return (move,)
        return None

    def _push(self, move):
        self.history.append((xiangqi.after(self.board, move), xiangqi.other(self.side), move))

    def _follow(self, seen):
        """Take over what has happened on the board. False when nothing has, None when it is not understood."""
        way = self._way(seen)
        if way is None or way == []:
            return None if way is None else False
        if isinstance(way, int):
            del self.history[way + 1:]
            self.say('重新开局。' if way == 0 else '好，悔棋，回到前面的局面。')
        elif isinstance(way, tuple):
            del self.history[-1]
            self._push(way[0])
        else:
            self._push(way[0])
        return True

    # -- playing --
    async def play(self):
        """The whole game. Returns what to tell the user at its end."""
        try:
            while True:
                end = self._ending()
                if end:
                    return end
                await (self._move() if self.side == self.mine else self._wait())
        except _Over as over:
            return str(over)
        finally:
            self.stop.set()

    def _ending(self):
        rounds = f'共 {len(self.history) // 2} 回合。'
        winner = xiangqi.over(self.board, self.side)
        if winner:
            how = '将死' if xiangqi.checked(self.board, self.side) else '困毙'
            return f'{how}，{"我" if winner == self.mine else "你"}赢了！{rounds}想再下就说「再来一局」。'
        if sum(board == self.board and side == self.side for board, side, _ in self.history) >= REPEATS:
            return f'同一个局面出现了 {REPEATS} 次，算和棋。{rounds}'
        men = [90 - board.count('.') for board, _, _ in self.history[-QUIET_PLIES - 1:]]
        if len(men) > QUIET_PLIES and men[0] == men[-1]:
            return f'{QUIET_PLIES // 2} 回合没有吃子，算和棋。{rounds}'
        return None

    async def _wait(self):
        """Until the user has moved."""
        self.doing('轮到你走')
        began = since = time.monotonic()
        told = False
        while True:
            held = self.held()  # asked before the picture is taken, which may show a piece that is still on its way
            seen = await self.look()
            now = time.monotonic()
            if held:  # a piece that is being dragged is not a move yet
                since = now
            elif seen is not None:
                done = self._follow(seen)
                if done:
                    return
                if done is False:
                    since, told = now, False
            if now - since > LOST_S:
                raise Trouble('一直看不清棋盘，这局先到这里')
            if now - since > STRANGE_S and not told:
                told = True
                self.say('我看不懂现在的棋盘：可能被弹窗挡住、窗口最小化了，或者走了一步不合规则的棋。恢复以后我接着下。')
            if now - began > IDLE_S:
                raise _Over('等了半小时没有走棋，这局先到这里。')
            await asyncio.sleep(SOON_S if seen is None and self.shown is not None else LOOK_S)

    async def _move(self):
        began, board, side = time.monotonic(), self.board, self.side
        self.doing('在想怎么走')
        before = [xiangqi.write(b) for b, s, _ in self.history if s != side]
        self.stop.clear()
        if self.wish == 'end':
            raise _Over('好，这局就到这里。')
        thinking = asyncio.ensure_future(asyncio.to_thread(self.player.choose, board, side, before, self.stop.is_set))
        try:
            while not thinking.done():
                self.check()
                await asyncio.wait({thinking}, timeout=.1)
            move = thinking.result()
        finally:
            self.stop.set()
        if self.calm is not None:
            await self.calm()
        if not await self._still(board):
            return  # the user took a move back or moved this side's piece; go on from there
        wanted, name = xiangqi.after(board, move), xiangqi.name(board, move)
        self.doing(f'走 {name}')
        for tried in range(TRIES):
            for p in move if tried % 2 == 0 else move[1:]:  # the piece may have been picked up already
                if p != move[0]:
                    await asyncio.sleep(SLOW_PICK_S if tried else PICK_S)
                await self._reach(self.eye.point(p))
                await asyncio.to_thread(self.press, *self.eye.point(p))
            until = time.monotonic() + LANDS_S
            while time.monotonic() < until:
                seen = await self.look()
                if seen is None or seen == board:
                    await asyncio.sleep(SOON_S)
                    continue
                if seen != wanted:
                    reply = xiangqi.between(wanted, seen)
                    if reply and reply in xiangqi.legal(wanted, xiangqi.other(side)):  # answered at once
                        self._landed(board, move, name, began)
                        self._push(reply)
                        return
                    if self._follow(seen):
                        return
                    await asyncio.sleep(.06)  # half of a movement
                    continue
                self._landed(board, move, name, began)
                return
        raise Trouble(f'我想走「{name}」，点了 {TRIES} 次棋盘都没有反应。这个窗口可能不接受后台点击，这局没法继续')

    def _landed(self, board, move, name, began):
        self.times.append(time.monotonic() - began)
        self._push(move)
        taken = board[move[1]]
        words = f'我走「{name}」' + (f'，吃掉你的{xiangqi._NAMES[taken]}' if taken != '.' else '')
        if xiangqi.legal(self.board, self.side):
            self.say(words + ('，将军！' if xiangqi.checked(self.board, self.side) else '。') + '轮到你了。')

    async def _still(self, board):
        """Look again right before pressing: True when the board is as it was when the thinking began."""
        until, told = time.monotonic() + LOST_S, time.monotonic() + STRANGE_S
        while time.monotonic() < until:
            seen = await self.look()
            if seen == board:
                return True
            if seen is not None and self._follow(seen):
                return False
            if time.monotonic() > told:
                told = until
                self.say('轮到我走，但我现在看不清棋盘。恢复以后我接着下。')
            await asyncio.sleep(SOON_S if time.monotonic() < until - LOST_S + STRANGE_S else LOOK_S)
        raise Trouble('一直看不清棋盘，这局先到这里')

    async def _reach(self, spot):
        """Wait while another window lies over this point, so that nothing else is ever pressed."""
        until, told = time.monotonic() + LOST_S, False
        while not await asyncio.to_thread(self.window.free, *spot):
            self.check()
            if self.wish == 'end':
                raise _Over('好，这局就到这里。')
            if not told:
                told = True
                self.say('棋盘被别的窗口挡住了，挪开以后我再走。')
            if time.monotonic() > until:
                raise Trouble('棋盘一直被挡住，这局先到这里')
            await asyncio.sleep(.3)


class _Over(Exception):
    """The game ends without a winner. The text is for the user."""


# --- beginning ------------------------------------------------------------------------------------

def _edge():
    import winreg
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            path = winreg.QueryValue(hive, r'SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe')
            if os.path.isfile(path):
                return path
        except OSError:
            pass
    return None


def open_board(black_below=False):
    """Skydive's own board, in a window of its own."""
    address = OWN_BOARD.as_uri() + ('#black' if black_below else '')
    edge = _edge()
    if edge:
        subprocess.Popen([edge, f'--app={address}', '--window-size=820,900'], close_fds=True)
    else:
        os.startfile(str(OWN_BOARD))


def _ready(screen, root):
    """(window, eye, board, move) when a game can begin in this window, else None."""
    import boardeye
    window = Window(screen, root)
    try:
        picture = window.picture()
        return None if picture is None else (window, *boardeye.learn(picture))
    except (boardeye.NotFound, Trouble):
        return None


def find_board(screen, check=lambda: None, only=''):
    """The first window, from the front, that shows a board at the beginning of a game."""
    titles, skipped = dict(screen.windows()), ''
    for root, box in screen.layout()[:12]:
        check()
        if screen.is_taskbar(root) or only not in titles.get(root, '') or not titles.get(root) or box[2] - box[0] < 240 or box[3] - box[1] < 260:
            continue
        ready = _ready(screen, root)
        if ready is None:
            continue
        sign = online((titles[root], *screen.texts(root)))
        if not sign:
            return ready
        skipped = sign
    if skipped:
        raise Trouble(f'这个棋盘像是联网对战（写着「{skipped}」）。我只和你本人下棋，不替人在网上对局')
    return None


def _renew(screen, check):
    """Press 重新开始 on Skydive's own board when its game is over. The user has asked for another one."""
    for root, title in screen.windows():
        if OWN_TITLE in title and any(re.search('获胜|平局', text) for text in screen.texts(root)):
            button = next((c for c in screen.controls(root) if c.name == '重新开始'), None)
            if button is not None and screen.root_at(button.x, button.y) == root:
                check()
                screen.bg.engine().click(button.x, button.y)
                time.sleep(.4)
                return True
    return False


async def begin(screen, args, *, say, doing, check, calm=None, trace=None, opener=open_board):
    """A game that is ready to be played."""
    if str(args.get('game') or 'xiangqi').lower() not in ('xiangqi', '象棋', '中国象棋', 'chinese chess'):
        raise Trouble('现在只会自己陪下中国象棋')
    level = args.get('level') if args.get('level') in xiangqi.LEVELS else 'normal'
    side = args.get('side') if args.get('side') in (RED, BLACK) else ''
    doing('在找棋盘')
    if args.get('again'):
        await asyncio.to_thread(_renew, screen, check)
    found, opened = await asyncio.to_thread(find_board, screen, check), False
    if found is None:
        opener(side == RED)
        opened, until = True, time.monotonic() + 15
        while found is None and time.monotonic() < until:
            check()
            await asyncio.sleep(.4)
            found = await asyncio.to_thread(find_board, screen, check, OWN_TITLE)
        if found is None:
            raise Trouble('没有看到开局的象棋棋盘，我自己的棋盘也没能打开')
    window, eye, board, move = found
    mine = side or (RED if eye.flipped else BLACK)  # the user sits below

    def press(x, y):
        if trace is not None:
            trace(*window.spot(x, y))
        window.press(x, y)
    game = Game(window, eye, board, move, mine, level, say=say, doing=doing, check=check, calm=calm, press=press, held=button_down)
    say(('没有看到开局的棋盘，我打开了自己的棋盘。' if opened else '看到棋盘了。') + f'你执{"黑" if mine == RED else "红"}，'
        + ('我先走' if mine == RED and not move else '你先走' if not move else '我接着走' if mine == BLACK else '轮到你')
        + f'，难度「{LEVEL_NAMES[level]}」。想停就说「不下了」。')
    return game
