"""Actions written as JSON in the model's own words, shortcuts that name their window, and a task that finds no way.

2026-12-28: asked for a new workbook the model sent {"verb":"click","x":170,"y":180,"text":"空白工作簿"} again and again.
Only "name" was read, so each one was refused as a click without a name, for two minutes.
"""
import own_home  # noqa: F401  (first: keeps the tests out of the real memory)
import asyncio
import unittest

import phrases
from screens import BUTTON, FakeScreen, keypad
from skydive_agent.actions.parser import parse_action_line
import targets
from targets import Control, TargetError, click_label, drag_labels, plan_press, tidy, typed
from test_session import RuntimeTests, TargetRuntimeTests
import voice

Base = TargetRuntimeTests
del RuntimeTests, TargetRuntimeTests  # their own tests run elsewhere


class SpellingTests(unittest.TestCase):
    def test_a_click_is_understood_in_every_spelling(self):
        for line in ('{"verb":"click","x":170,"y":180,"text":"空白工作簿"}',
                     '{"verb": "click", "x": "170", "y": "180", "name": "空白工作簿"}',
                     '{"verb":"click","coordinate":[170,180],"button":"空白工作簿"}',
                     '{"verb":"click","at":[160,170,180,190],"title":"空白工作簿"}',
                     'click 170 180 "空白工作簿"'):
            cmd = tidy(parse_action_line(line))
            self.assertEqual((cmd.args['x'], cmd.args['y'], click_label(cmd)), (170, 180, '空白工作簿'), line)
            self.assertEqual(tidy(cmd).args, cmd.args)
        cmd = tidy(parse_action_line('{"verb":"click","x":1,"y":2,"button":"right","text":"图片"}'))
        self.assertEqual((cmd.args['button'], click_label(cmd)), ('right', '图片'))
        # A click without a name stays one: words of the JSON itself are no name.
        self.assertEqual(click_label(parse_action_line('{"verb": "click", "x": 1, "y": 2, "button": "left"}')), '')

    def test_other_actions_too(self):
        for line, wanted in (('{"verb":"hotkey","keys":"ctrl+n","window":"Excel"}',
                              {'keys': ['ctrl', 'n'], 'into': 'Excel'}),
                             ('{"verb":"hotkey","keys":["Ctrl","N"]}', {'keys': ['ctrl', 'n'], 'into': ''}),
                             ('hotkey ctrl+n into "工作簿1 - Excel"', {'keys': ['ctrl', 'n'], 'into': '工作簿1 - Excel'}),
                             ('hotkey ctrl+n', {'keys': ['ctrl', 'n']}),
                             ('{"verb":"press","key":"+"}', {'keys': ['+'], 'into': ''})):
            self.assertEqual(tidy(parse_action_line(line)).args, wanted, line)
        self.assertEqual(tidy(parse_action_line('{"verb":"open_app","name":"Excel"}')).args['text'], 'Excel')
        self.assertEqual(typed(parse_action_line('{"verb":"type","text":"a \\n","field":"正文"}')), ('a \n', '正文'))
        self.assertEqual(drag_labels(parse_action_line('{"verb":"drag","x1":1,"y1":2,"x2":3,"y2":4}')), ('', ''))
        self.assertEqual(drag_labels(parse_action_line('{"verb":"drag","from":[1,2],"to":[3,4],"source":"a","target":"b"}')), ('a', 'b'))

    def test_a_place_is_needed(self):
        for line in ('{"verb":"click","text":"空白工作簿"}', '{"verb":"click","x":"left","y":2,"text":"a"}'):
            with self.assertRaisesRegex(TargetError, 'say where'):
                targets.placed(tidy(parse_action_line(line)), 'x', 'y')

    def test_a_shortcut_goes_to_the_window_it_names(self):
        screen = FakeScreen(windows=((1, '聊天'), (2, '工作簿1 - Excel'), (3, '工作簿2 - Excel')))
        self.assertEqual(plan_press(screen, ['ctrl', 'n'], '工作簿1 - Excel').root, 2)
        with self.assertRaisesRegex(TargetError, 'several windows'):
            plan_press(screen, ['ctrl', 'n'], 'Excel')
        with self.assertRaisesRegex(TargetError, r'no window is called "Word".*"聊天"'):
            plan_press(screen, ['ctrl', 'n'], 'Word')
        with self.assertRaisesRegex(TargetError, r'hotkey ctrl\+n into "window title"'):  # never a guess
            plan_press(screen, ['ctrl', 'n'])


class WordTests(unittest.TestCase):
    def test_stop_said_in_a_hurry(self):
        for text in ('停停停停停', '停', '停下来。', '别点了', '快停下！', '别动，别动', 'stop stop', '不要乱点了'):
            self.assertTrue(phrases.is_stop(text), text)
        for text in ('', '停车场在哪', '停止播放音乐', '不要点赞', '别点那个按钮', '停一下音乐', '别动这个文件', '继续'):
            self.assertFalse(phrases.is_stop(text), text)

    def test_get_rid_of_yourself(self):
        for text in ('干掉你自己。', '把你自己干掉', '你把自己杀掉吧', '结束掉自己'):
            self.assertTrue(phrases.is_close(text), text)
        for text in ('干掉这个文件', '把第三行干掉', '结束掉这个任务'):
            self.assertFalse(phrases.is_close(text) or phrases.speaks_of_closing(text), text)


class SpellingRuntimeTests(Base):
    async def test_the_click_of_that_day_works_at_once(self):
        where = next((i.x, i.y) for i in keypad() if i.name == '7')
        result = await self.go('{"verb":"click","x":%d,"y":%d,"text":"7"}\n' % where, 'done "好"\n')
        self.assertEqual((result['status'], self.entered, len(self.asked)), ('completed', '7', 2))

    async def test_ctrl_n_on_a_start_page_presses_the_blank_tile(self):
        self.screen.items, self.screen.keypad = [Control('空白工作簿', '', BUTTON, 300, 200),
                                                 Control('公式教程', '', BUTTON, 500, 200)], False
        await self.go('hotkey ctrl+n into "微信"\n', 'hotkey ctrl+n into "電卓"\n', 'done "好"\n')
        self.assertIn('blank tile is covered', str(self.asked[1]))  # the window in front is another one
        self.assertIn('"空白工作簿" was pressed instead', str(self.asked[2]).replace('\\', ''))
        self.assertEqual([call.args[0].verb for call in self.deliver.call_args_list], ['click'])
        self.assertIsNone(targets.blank_tile(self.screen, 1, ['ctrl', 's']))

    async def test_a_refusal_shows_the_line_to_send(self):
        where = next((i.x, i.y) for i in keypad() if i.name == '7')
        await self.go('click %d %d\n' % where, 'done "好"\n')
        self.assertIn('click %d %d "7"' % where, str(self.asked[1]).replace('\\', ''))

    async def test_a_task_without_a_way_stops(self):
        with self.assertRaises(asyncio.CancelledError):
            await self.go(*[f'click {100 + n} 100 "没有{n}"\n' for n in range(40)])
        self.assertEqual((self.entered, self.session.misses), ('', voice.STUCK_STOP))
        self.assertIn('没有', self.session.stuck)
        self.assertNotIn('in a row', str(self.asked[2]))
        self.assertTrue(any('refusal number 3 in a row' in str(asked) for asked in self.asked))
        self.assertIn('不再乱点', voice.stuck_notice('新建工作簿', self.session.stuck)['text'])

    async def test_a_step_that_works_starts_the_count_again(self):
        where = next((i.x, i.y) for i in keypad() if i.name == '7')
        lines = [f'click {100 + n} 100 "没有{n}"\n' for n in range(4)]
        await self.go(*lines, 'click %d %d "7"\n' % where, *lines, 'done "好"\n')
        self.assertEqual((self.entered, self.session.misses), ('7', 4))


for name in [name for name in dir(Base) if name.startswith('test')]:
    if name not in vars(SpellingRuntimeTests):
        setattr(SpellingRuntimeTests, name, None)  # inherited tests run in their own file

del Base

if __name__ == '__main__':
    unittest.main()
