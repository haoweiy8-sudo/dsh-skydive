"""The board game without a screen: a painted board, a pretended window and a user made of code."""
import asyncio
import random
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent))
import own_home  # noqa: E402,F401
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import boardeye  # noqa: E402
import gameplay  # noqa: E402
import xiangqi  # noqa: E402
from xiangqi import BLACK, RED  # noqa: E402

FONT = r'C:\Windows\Fonts\msyh.ttc'


def paint(board, cell=52, turned=False, at=(70, 60), size=(620, 680), cover=None):
    picture = Image.new('RGB', size, '#dfe6ea')
    draw, (x, y) = ImageDraw.Draw(picture), at
    for r in range(10):
        draw.line((x, y + r * cell, x + 8 * cell, y + r * cell), '#553311', 2)
    for c in range(9):
        for a, b in ((0, 4), (5, 9)) if c % 8 else ((0, 9),):
            draw.line((x + c * cell, y + a * cell, x + c * cell, y + b * cell), '#553311', 2)
    for top in (0, 7):
        draw.line((x + 3 * cell, y + top * cell, x + 5 * cell, y + (top + 2) * cell), '#553311', 2)
        draw.line((x + 5 * cell, y + top * cell, x + 3 * cell, y + (top + 2) * cell), '#553311', 2)
    font, half = ImageFont.truetype(FONT, round(cell * .5)), cell * .42
    for p, man in enumerate(board[::-1] if turned else board):
        if man != '.':
            r, c = divmod(p, 9)
            spot, ink = (x + c * cell, y + r * cell), '#c02018' if man.isupper() else '#181818'
            draw.ellipse((spot[0] - half, spot[1] - half, spot[0] + half, spot[1] + half), '#f8ecd0', ink, 2)
            draw.text(spot, xiangqi._NAMES[man], ink, font, 'mm')
    if cover:
        draw.rectangle(cover, '#ffffff')
    return picture


class Table:
    """A program with a board. Takes presses like the real one and lets a pretended user move."""

    def __init__(self, turned=False, deaf=0):
        self.past, self.picked, self.turned, self.deaf = [(xiangqi.parse(xiangqi.START), RED)], None, turned, deaf
        self.presses, self.cover, self.blocked, self.gone, self.look = [], None, False, False, {}
        self.screen, self.root, self.reply = None, 1, None

    board = property(lambda self: self.past[-1][0])
    side = property(lambda self: self.past[-1][1])

    def move(self, move):
        assert move in xiangqi.legal(self.board, self.side), move
        self.past.append((xiangqi.after(self.board, move), xiangqi.other(self.side)))

    def picture(self):
        if self.gone:
            raise gameplay.Trouble('棋盘窗口关掉了，这局就到这里')
        return paint(self.board, turned=self.turned, cover=self.cover, **self.look)

    def spot(self, x, y): return round(x), round(y)

    def free(self, x, y): return not self.blocked

    def press(self, x, y):
        cell, at = self.look.get('cell', 52), self.look.get('at', (70, 60))
        p = round((y - at[1]) / cell) * 9 + round((x - at[0]) / cell)
        p = 89 - p if self.turned else p
        self.presses.append(p)
        if self.deaf:
            self.deaf -= 1
            return
        if xiangqi.owner(self.board[p]) == self.side:
            self.picked = None if self.picked == p else p
        elif self.picked is not None and (self.picked, p) in xiangqi.legal(self.board, self.side):
            self.move((self.picked, p))
            self.picked = None
            if self.reply:
                self.move(self.reply(self.board, self.side))
        else:
            self.picked = None


async def until(test, playing, seconds=20):
    """Wait for something in a game. A game that has broken off, or hangs, ends the test and not the other way round."""
    end = asyncio.get_running_loop().time() + seconds
    while not test():
        if playing.done():
            raise AssertionError(f'the game is over: {playing.result()}')
        if asyncio.get_running_loop().time() > end:
            raise AssertionError('not in time')
        await asyncio.sleep(.02)


def start(table, level='easy', mine=None, **more):
    eye, board, move = boardeye.learn(table.picture())
    said = []
    game = gameplay.Game(table, eye, board, move, mine or (RED if eye.flipped else BLACK), level, say=said.append, doing=lambda text: None,
                         check=more.pop('check', lambda: None), player=xiangqi.Player(level, seconds=.05, seed=1), **more)
    game.said = said
    return game


class Requests(unittest.TestCase):
    def test_a_whole_sentence_begins_a_game(self):
        for text, level, side in (('陪我下象棋', 'normal', ''), ('陪我玩一局中国象棋吧', 'normal', ''), ('我们来下一盘象棋，简单一点', 'easy', ''), ('和我下象棋，你先走，难度困难', 'hard', 'red'),
                                  ('陪我下象棋，我执黑', 'normal', 'red'), ('陪我下棋，中国象棋，我先走', 'normal', 'black'), ('下象棋', 'normal', '')):
            got = gameplay.request(text)
            self.assertIsNotNone(got, text)
            self.assertEqual((got['level'], got['side']), (level, side), text)

    def test_other_wishes_go_to_the_model(self):
        for text in ('教我下象棋', '象棋的规则是什么', '搜一下象棋视频', '陪我下国际象棋', '打开天天象棋', '把象棋比赛的报名表填好', '在天天象棋里帮我打排位', '陪我玩五子棋', '再来一局'):
            self.assertIsNone(gameplay.request(text), text)

    def test_one_more_is_the_same_game_again(self):
        last = {'op': 'play', 'game': 'xiangqi', 'level': 'hard', 'side': 'red'}
        self.assertEqual(gameplay.request('再来一局吧', last), {**last, 'again': True})

    def test_online_play_is_recognised(self):
        self.assertTrue(gameplay.online(['天天象棋', '排位赛']))
        self.assertTrue(gameplay.online(['Ranked match']))
        self.assertFalse(gameplay.online(['Skydive 象棋', '轮到红方', '悔棋', '重新开始', '人机对战']))


class Eye(unittest.TestCase):
    def test_positions_of_a_game_either_way_round(self):
        rng = random.Random(3)
        for turned in (False, True):
            eye, board, move = boardeye.learn(paint(xiangqi.parse(xiangqi.START), turned=turned))
            self.assertEqual((eye.flipped, move), (turned, None))
            side = RED
            for n in range(40):
                board, side = xiangqi.after(board, rng.choice(xiangqi.legal(board, side))), xiangqi.other(side)
                if n % 8 == 0:
                    self.assertEqual(eye.position(paint(board, turned=turned)), board)

    def test_red_may_have_moved_already(self):
        board = xiangqi.after(xiangqi.parse(xiangqi.START), (64, 67))
        _, seen, move = boardeye.learn(paint(board))
        self.assertEqual((seen, move), (board, (64, 67)))

    def test_only_points_that_changed_are_read_again_with_the_same_result(self):
        board, side, rng = xiangqi.parse(xiangqi.START), RED, random.Random(4)
        eye, *_ = boardeye.learn(paint(board))
        for n in range(12):
            board, side = xiangqi.after(board, rng.choice(xiangqi.legal(board, side))), xiangqi.other(side)
            picture = paint(board, cover=(150, 150, 260, 260) if n == 6 else None)  # something lies over it for a moment
            fresh = eye.moved_to(eye.grid)
            with patch.object(boardeye, '_fullness', wraps=boardeye._fullness) as looked:
                seen = eye.position(picture)
            self.assertEqual((seen, list(eye.sure)), (fresh.position(picture), list(fresh.sure)))
            self.assertLess(looked.call_count, 30)
            if n != 6:
                self.assertEqual(seen, board)

    def test_no_board(self):
        empty = Image.new('RGB', (600, 600), 'white')
        grid = paint(['.'] * 90)
        for picture in (empty, grid):
            with self.assertRaises(boardeye.NotFound):
                boardeye.learn(picture)


class Play(unittest.IsolatedAsyncioTestCase):
    async def user(self, table, game, moves, seed=5):
        """Plays at random for `moves` moves, then leaves."""
        rng = random.Random(seed)
        for _ in range(moves):
            while table.side == game.mine or game.side == game.mine:
                await asyncio.sleep(.02)
            legal = xiangqi.legal(table.board, table.side)
            if not legal:
                return
            table.move(rng.choice(legal))
        while table.side == game.mine or game.side == game.mine:
            await asyncio.sleep(.02)
        game.hear('不下了')

    async def run_game(self, table, game, moves):
        user = asyncio.create_task(self.user(table, game, moves))
        try:
            return await asyncio.wait_for(game.play(), 60)
        finally:
            user.cancel()

    async def test_moves_alternate_and_the_user_can_end_it(self):
        for turned in (False, True):
            table = Table(turned)
            game = start(table)
            told = await self.run_game(table, game, 4)
            self.assertIn('到这里', told)
            self.assertEqual(game.board, table.board)
            self.assertEqual(len(game.times), 5 if turned else 4)
            self.assertEqual(len(table.presses), 2 * len(game.times))

    async def test_a_press_that_does_nothing_is_repeated(self):
        for deaf in (1, 2):
            table = Table(deaf=deaf)
            game = start(table, mine=RED)
            with patch.object(gameplay, 'LANDS_S', .5):
                await self.run_game(table, game, 0)
            self.assertEqual(len(game.times), 1)
            self.assertEqual(game.board, table.board)

    async def test_a_window_that_takes_no_presses_ends_the_game_honestly(self):
        table = Table(deaf=999)
        with patch.object(gameplay, 'LANDS_S', .2), self.assertRaisesRegex(gameplay.Trouble, '没有反应'):
            await asyncio.wait_for(start(table, mine=RED).play(), 30)

    async def test_an_opponent_that_answers_at_once(self):
        table = Table()
        table.reply = lambda board, side: xiangqi.legal(board, side)[0]
        game = start(table, mine=RED)
        playing = asyncio.create_task(game.play())
        await until(lambda: not (len(game.times) < 3), playing)
        game.hear('我认输')
        await asyncio.wait_for(playing, 10)
        self.assertGreaterEqual(len(table.past), 7)

    async def test_a_piece_that_is_still_being_dragged_is_not_a_move(self):
        table, holding = Table(), [True]
        game = start(table, held=lambda: holding[0])
        playing = asyncio.create_task(game.play())
        table.move((64, 65))  # the piece rests here for a moment, with the button down
        with patch.object(gameplay, 'STRANGE_S', .3):
            await asyncio.sleep(.6)
        self.assertEqual((len(game.history), table.presses, game.said), (1, [], []))
        del table.past[1:]
        table.move((64, 67))
        holding[0] = False
        await until(lambda: game.times, playing)
        self.assertEqual(game.history[1][2], (64, 67))
        game.hear('不下了')
        await asyncio.wait_for(playing, 10)

    async def test_a_piece_let_go_while_the_board_is_being_read(self):
        table, holding = Table(), [True]
        game = start(table, held=lambda: holding[0])
        real = game._read

        def read(picture):  # takes a while, and the user goes on and drops the piece elsewhere meanwhile
            seen = real(picture)
            if holding[0] and len(table.past) == 2:
                time.sleep(.1)
                del table.past[1:]
                table.move((64, 67))
                holding[0] = False
            return seen
        game._read = read
        playing = asyncio.create_task(game.play())
        table.move((64, 65))
        await until(lambda: game.times, playing)
        self.assertEqual(game.history[1][2], (64, 67))
        game.hear('不下了')
        await asyncio.wait_for(playing, 10)

    async def test_another_move_instead_of_the_one_it_has_seen(self):
        table = Table()
        game = start(table)
        choose = game.player.choose

        def think(*args):
            if len(table.past) == 2 and table.past[1][0] == xiangqi.after(table.past[0][0], (64, 65)):
                del table.past[1:]  # taken back and played differently while it thinks
                table.move((64, 67))
            return choose(*args)
        game.player.choose = think
        playing = asyncio.create_task(game.play())
        table.move((64, 65))
        await until(lambda: game.times, playing)
        self.assertEqual((game.history[1][2], game.board), ((64, 67), table.board))
        game.hear('不下了')
        await asyncio.wait_for(playing, 10)

    async def test_taking_a_move_back(self):
        table = Table()
        game = start(table)
        playing = asyncio.create_task(game.play())
        table.move((64, 67))
        await until(lambda: not (len(game.history) < 3), playing)
        del table.past[1:]
        await until(lambda: not (len(game.history) > 1), playing)
        self.assertEqual(game.side, RED)
        table.move((54, 45))
        await until(lambda: not (len(game.history) < 3), playing)
        game.hear('不玩了')
        await asyncio.wait_for(playing, 10)
        self.assertEqual(game.board, table.board)

    async def test_a_covered_board_is_waited_for_and_nothing_else_is_pressed(self):
        table = Table()
        game = start(table, mine=RED)
        table.blocked = True
        playing = asyncio.create_task(game.play())
        await asyncio.sleep(1)
        self.assertEqual(table.presses, [])
        self.assertTrue(any('挡住' in text for text in game.said))
        table.blocked = False
        await until(lambda: game.times, playing)
        game.hear('不下了')
        await asyncio.wait_for(playing, 10)

    async def test_a_dialog_over_the_board(self):
        table = Table()
        game = start(table)
        table.cover = (100, 100, 500, 500)
        with patch.object(gameplay, 'STRANGE_S', .3):
            playing = asyncio.create_task(game.play())
            await asyncio.sleep(1.5)
            self.assertEqual(sum('看不懂' in text for text in game.said), 1)
            self.assertEqual(table.presses, [])
            table.cover = None
            table.move((64, 67))
            await until(lambda: not (len(game.times) < 1), playing)
            game.hear('不下了')
            await asyncio.wait_for(playing, 10)

    async def test_the_window_changes_its_size(self):
        table = Table()
        game = start(table)
        playing = asyncio.create_task(game.play())
        await asyncio.sleep(.5)
        table.look = {'cell': 66, 'at': (110, 90), 'size': (780, 800)}
        table.move((64, 67))
        await until(lambda: not (len(game.times) < 1), playing)
        game.hear('不下了')
        await asyncio.wait_for(playing, 10)
        self.assertEqual(game.board, table.board)

    async def test_closing_the_window_and_stopping(self):
        table = Table()
        game = start(table)
        table.gone = True
        with self.assertRaisesRegex(gameplay.Trouble, '关掉'):
            await asyncio.wait_for(game.play(), 10)
        stop = Mock(side_effect=[None] * 6 + [asyncio.CancelledError])
        game = start(Table(), check=stop)
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(game.play(), 10)
        self.assertTrue(game.stop.is_set())

    async def test_who_has_won_and_when_it_is_a_draw(self):
        game = start(Table())
        lost = xiangqi.parse('3k5/3R5/3R5/9/9/9/9/9/9/4K4')
        game.history = [(lost, BLACK, None)]
        self.assertIn('你赢了', await game.play())
        game.mine = RED
        self.assertIn('我赢了', await game.play())
        game.history = [(game.history[0][0], RED, None)] + [(xiangqi.parse(xiangqi.START), side, None) for side in (RED, BLACK) * 4][:7]
        self.assertIn('和棋', await game.play())

    async def test_words_during_the_game(self):
        game = start(Table())
        self.assertFalse(game.hear('今天天气不错'))
        self.assertTrue(game.hear('简单一点'))
        self.assertEqual(game.player.level, 'easy')
        self.assertTrue(game.hear('换成困难'))
        self.assertEqual(game.player.level, 'hard')
        self.assertIsNone(game.wish)
        self.assertTrue(game.hear('不下了吧'))


class Begin(unittest.IsolatedAsyncioTestCase):
    def screen(self, texts=()):
        return Mock(**{'windows.return_value': [(7, '象棋')], 'layout.return_value': [(7, (0, 0, 620, 680))], 'is_taskbar.return_value': False,
                       'texts.return_value': list(texts), 'controls.return_value': []})

    async def test_a_board_that_is_there_is_used(self):
        table, opener = Table(turned=True), Mock()
        with patch.object(gameplay, 'Window', lambda screen, root: table):
            game = await gameplay.begin(self.screen(), {}, say=Mock(), doing=Mock(), check=Mock(), opener=opener)
        self.assertEqual(game.mine, RED)  # the user sits below, with black
        opener.assert_not_called()

    async def test_online_play_is_refused(self):
        with patch.object(gameplay, 'Window', lambda screen, root: Table()), self.assertRaisesRegex(gameplay.Trouble, '联网对战'):
            await gameplay.begin(self.screen(['排位赛 第 3 局']), {}, say=Mock(), doing=Mock(), check=Mock(), opener=Mock())

    async def test_without_a_board_the_own_one_is_opened(self):
        screen, opened = self.screen(), []

        def opener(black_below):
            opened.append(black_below)
            screen.windows.return_value = [(8, 'Skydive 象棋')]
            screen.layout.return_value = [(8, (0, 0, 620, 680))]

        def window(_, root):
            if root == 7:
                raise gameplay.Trouble('')
            return Table(turned=True)
        with patch.object(gameplay, 'Window', window), patch.object(gameplay, '_ready', lambda s, r: None if r == 7 else (window(s, r), *boardeye.learn(window(s, r).picture()))):
            game = await gameplay.begin(screen, {'side': 'red'}, say=Mock(), doing=Mock(), check=Mock(), opener=opener)
        self.assertEqual((opened, game.mine), ([True], RED))


class InSession(unittest.IsolatedAsyncioTestCase):
    async def test_words_while_playing_neither_stop_the_game_nor_reach_the_model(self):
        import voice
        session = voice.VoiceSession(lambda *a: None, mic=False, memory=Mock())
        session.notes, session._submit = Mock(), AsyncMock()
        session.game = Mock(**{'hear.return_value': False})
        await session._dispatch(Mock(), '今天吃什么', 'voice')
        session.notes.say.assert_not_called()
        await session._dispatch(Mock(), '打开计算器', 'typed')
        session.notes.say.assert_called_once()
        session._submit.assert_not_called()

    def test_the_sentence_needs_no_model(self):
        import voice
        engine = Mock(_taskbar_apps=None)
        engine.executor.last_game = None
        command = voice.VoiceSession._known(engine, '陪我下象棋')
        self.assertEqual((command.verb, command.args['game']), ('game', 'xiangqi'))


if __name__ == '__main__':
    unittest.main()
