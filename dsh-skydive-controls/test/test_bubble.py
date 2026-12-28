"""The text under the bar: line breaks, writing letter by letter, its place, and the words for each step."""
import own_home  # noqa: F401  (first: keeps the tests out of the real memory)
import gc
import tkinter as tk
import unittest

from bar_view import BarView
from bubble import Bubble, Layout, typeface, wrap
from phrases import doing
import skin as looks

LONG = '我把下载文件夹里的发票按月份整理好了，一共 37 个文件。' * 30


class Paper:
    """Stands in for the window: remembers what was shown and where."""
    hwnd = 1

    def __init__(self):
        self.shown, self.at, self.pictures = False, None, 0

    def place(self, picture, x, y):
        self.pictures += getattr(self, 'last', None) is not picture
        self.shown, self.at, self.last = True, (x, y), picture

    def hide(self):
        self.shown = False


class LayoutTests(unittest.TestCase):
    def test_lines_fit_and_nothing_is_lost(self):
        text = '打开 https://example.com/a/very/long/address/that/does/not/fit/anywhere 之后，点「保存」。Then press the button!'
        lines = wrap(text, 12, len)
        self.assertEqual(''.join(''.join(lines).split()), ''.join(text.split()))
        self.assertTrue(all(len(line) <= 13 for line in lines), lines)
        self.assertFalse([line for line in lines if line[:1] in tuple('，。」')], lines)
        self.assertEqual(wrap('一\n\n二\n', 9, len), ['一', '', '二'])

    def test_a_long_answer_gets_smaller_letters_and_stays_inside_the_screen(self):
        short, long = Layout('好了', 1.25, 700), Layout(LONG, 1.25, 700)
        self.assertGreater(short.type.size, long.type.size)
        self.assertLessEqual(long.height, 700)
        self.assertEqual(''.join(long.lines).replace(' ', ''), LONG.replace(' ', ''))
        self.assertTrue(Layout(LONG, 1.25, 120).lines[-1].endswith('…'))

    def test_letters_of_other_languages_are_not_empty_boxes(self):
        face = typeface(20)
        first = face._letter('中')[0]
        self.assertIsNot(face._letter('한')[0], first)
        self.assertIs(face._letter('文')[0], first)


class StepTests(unittest.TestCase):
    def test_every_action_has_plain_words(self):
        for verb, args, name, words in (
                ('click', {}, '保存', '点击「保存」'), ('click', {}, '', '点击'), ('type', {'text': '密码123'}, '搜索', '在「搜索」里输入'),
                ('type', {'text': 'x'}, '', '输入文字'), ('hotkey', {'keys': ['ctrl', 's']}, '', '按 Ctrl+S'),
                ('press', {'keys': ['enter']}, '', '按 回车'),
                ('open_url', {'text': 'https://www.bilibili.com/x?token=1'}, '', '打开网页 bilibili.com'),
                ('open_app', {'text': '记事本'}, '', '打开 记事本'),
                ('wait_for', {'text': '导出完成'}, '', '等「导出完成」出现'), ('say', {'text': 'x'}, '', ''), ('noop', {}, '', '')):
            self.assertEqual(doing(verb, args, name), words)
        self.assertLess(len(doing('click', {}, '很长' * 80)), 40)


class PanelTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.clean)
        self.protected, self.now = [], 0.0
        self.bubble = Bubble(self.root, 1.0, self.protected.append, Paper)

    def clean(self):
        self.root.destroy()
        self.root = self.bubble = self.view = None
        gc.collect()

    def run_for(self, seconds):
        for _ in range(round(seconds / .02)):
            self.now += .02
            moving = self.bubble.step(self.now)
        return moving

    def test_words_appear_one_after_another_and_then_it_rests(self):
        bubble = self.bubble
        bubble.show('设置在左下角的齿轮里，点一下就能打开。', '#14181f', '#ffffff')
        self.run_for(.3)
        early, width = int(bubble._letters), bubble._size[0]
        self.assertGreaterEqual(width, bubble.layout.size(early, True)[0], 'the words stick out')
        self.assertTrue(0 < early < bubble.layout.count, early)
        self.assertFalse(self.run_for(1.5), 'it still moves although nothing changes')
        self.assertEqual(int(bubble._letters), bubble.layout.count)
        self.assertGreater(bubble._size[0], width)
        pictures = bubble.sprite.pictures
        self.run_for(.5)
        self.assertEqual(bubble.sprite.pictures, pictures, 'drawn again without a change')
        self.assertEqual(self.protected, [1], 'the panel would be in screenshots')

    def test_a_long_answer_is_written_within_three_seconds(self):
        self.bubble.show(LONG, '#14181f', '#ffffff')
        self.run_for(3)
        self.assertEqual(int(self.bubble._letters), self.bubble.layout.count)

    def test_a_step_gives_way_to_a_reply_and_the_panel_fades_away(self):
        bubble = self.bubble
        bubble.show('点击「保存」', '#14181f', '#ffffff', step=True)
        self.assertTrue(self.run_for(.6) in (True, False) and bubble.sprite.shown)
        low = bubble.room
        bubble.show('已保存。\n文件在桌面上。', '#14181f', '#ffffff')
        self.run_for(1)
        self.assertGreater(bubble.room, low)
        bubble.show('', '#14181f', '#ffffff')
        self.assertEqual(bubble.room, 0)
        self.run_for(.1)
        self.assertTrue(bubble.sprite.shown, 'it should fade, not jump away')
        self.run_for(.3)
        self.assertFalse(bubble.sprite.shown)
        self.assertIsNone(bubble.box)

    def test_new_colours_do_not_write_the_text_again(self):
        self.bubble.show('你好', '#14181f', '#ffffff')
        self.run_for(1)
        self.bubble.show('你好', '#ffffff', '#1f7a3d')
        self.run_for(.02)
        self.assertEqual(int(self.bubble._letters), 2)

    def test_the_bar_goes_up_for_the_text_and_comes_back(self):
        view = self.view = BarView(self.root, looks.Skin(self.root, light=True), **{name: lambda *_: None for name in (
            'mic', 'stop', 'takeover', 'settings', 'close', 'send', 'answer')})
        root, places = self.root, [0]
        root.overrideredirect(True)
        root.winfo_y = lambda: places[-1]
        root.geometry = lambda text: places.append(int(text.split('+')[-1]))
        view.place()
        self.assertLess(places[-1], 40, 'it opens at the upper edge')
        view.place((root.winfo_screenwidth() // 2, root.winfo_screenheight() - 120))
        home, need = places[-1], 300

        def settle(room):
            for _ in range(30):
                view.settle(room)
            return places[-1]
        self.assertEqual(settle(0), home)
        up = settle(need)
        self.assertLessEqual(up + root.winfo_reqheight() + need, root.winfo_screenheight() - view.skin.px(48))
        self.assertEqual(settle(0), home)
        view._held = True
        self.assertEqual(settle(need), home, 'it must not pull against the hand of the user')


if __name__ == '__main__':
    unittest.main()
