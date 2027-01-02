"""Sentences that need no model, steps that name their target, and work on the desktop that is kept as a flow."""
import own_home  # noqa: F401  (first: keeps the tests out of the real memory)
import asyncio
import unittest
from unittest.mock import Mock, patch

import byname
import flows
import sentences
import targets
import voice
import work
from targets import Control
from test_session import RuntimeTests as _Runtime, big_picture

BUTTON, EDIT = 50000, targets.EDIT


def lines(phrase):
    found = sentences.commands(phrase, voice.instant_command)
    return None if found is None else [(c.verb, c.args) for c in found]


class SentenceTests(unittest.TestCase):
    def test_plain_sentences_become_steps(self):
        for phrase, verb, part in (('点击保存', 'click', {'label': '保存'}), ('点一下登录按钮', 'click', {'label': '登录'}), ('双击「我的 文档」', 'double_click', {'label': '我的 文档'}), ('往下滚', 'scroll', {'dy': 700}),
                                   ('向上翻一页', 'scroll', {'dy': -700}), ('回到顶部', 'hotkey', {'keys': ['ctrl', 'home']}), ('把记事本最大化', 'window', {'action': 'maximize', 'text': '记事本'}), ('显示桌面', 'window', {'action': 'minimize', 'text': 'all'}),
                                   ('切换到Excel', 'window', {'action': 'front', 'text': 'Excel'}), ('帮我保存一下', 'hotkey', {'keys': ['ctrl', 's']}), ('在 姓名 里输入：王小明', 'type', {'text': '王小明', 'into': '姓名'}), ('输入"hello world"', 'type', {'text': 'hello world', 'into': ''})):
            found = lines(phrase)
            self.assertEqual(len(found or ()), 1, phrase)
            self.assertEqual(found[0][0], verb, phrase)
            self.assertLessEqual(part.items(), found[0][1].items(), phrase)
        self.assertTrue(lines('在B站搜索猫咪')[0][1]['text'].startswith('https://search.bilibili.com/all?keyword=%E7'))

    def test_several_parts_and_text_with_commas(self):
        self.assertEqual([v for v, _ in lines('打开记事本，然后输入：你好，今天开会')], ['open_app', 'type'])
        self.assertEqual(lines('打开记事本，然后输入：你好，今天开会')[1][1]['text'], '你好，今天开会')
        self.assertEqual([v for v, _ in lines('在搜索框输入“苹果手机”并回车')], ['type', 'hotkey'])
        self.assertEqual([a['label'] for _, a in lines('点击确定，然后点击保存')], ['确定', '保存'])

    def test_what_needs_eyes_or_thought_goes_to_the_model(self):
        for phrase in ('点那个红色的按钮', '点击第一个视频', '切换到下一页', '百度搜索天气然后告诉我多少度', '打开计算器，算一下 3+5', '点击', '输入法设置', '写一篇作文', '把文件保存到桌面', '点击下载并安装', '往下滚找到价格', '搜索苹果',
                       '把这两个窗口最小化', '点评一下这篇文章', '在京东搜索最便宜的手机', '不要点击保存', '别保存', '为什么要点击保存', '保存了吗', '复制到新表里'):
            self.assertIsNone(lines(phrase), phrase)


class LocalTests(_Runtime):
    async def asyncSetUp(self):
        self.enterContext(patch('skydive_agent.actions.windows_executor.get_windows_primary_bounds', return_value=(0, 0, 1000, 600)))
        await super().asyncSetUp()
        self.enterContext(patch.object(voice, 'capture', side_effect=big_picture))
        self.enterContext(patch.object(voice, 'OPEN_WAIT_S', .3))
        self.enterContext(patch.object(byname, 'APPEAR_S', .6))
        self.enterContext(patch.object(byname, 'REPLAY_S', .6))
        from skydive_agent.actions import background_input as bg
        self.screen = self.engine.executor.screen
        self.enterContext(patch.object(bg, '_window_title', side_effect=lambda root: dict(self.screen.open).get(root, '')))
        self.enterContext(patch.object(bg, '_class_name', side_effect=lambda root: 'Notepad'))
        self.screen.bg = bg
        self.screen.items = [Control('文件', '', BUTTON, 100, 100), Control('保存', '', BUTTON, 300, 100), Control('备注', '', EDIT, 100, 300)]
        self.enterContext(patch.object(voice, 'settings_home', return_value=own_home.HOME))
        self.store = flows.Store(own_home.HOME)
        self.addCleanup(lambda: self.store.path.unlink(missing_ok=True))

    def pressed(self):
        return [(c.args[0].verb, c.args[0].args.get('x')) for c in self.deliver.call_args_list if c.args[0].verb in targets.CLICKS]

    async def say(self, phrase, *replies):
        self.replies = list(replies)
        command = self.session._known(self.engine, phrase)
        self.session.goal = phrase
        return await asyncio.wait_for(self.session.perform(self.engine, phrase, command, 'text'), 20)

    async def test_a_click_by_name_needs_no_model(self):
        result = await self.say('点击保存')
        self.assertEqual(result['status'], 'completed')
        self.assertEqual((self.asked, self.pressed()), ([], [('click', 300)]))

    async def test_what_is_not_there_goes_to_the_model_with_what_is_done(self):
        await self.say('点击保存，然后点击打印', 'done "没有打印"\n')
        self.assertEqual(self.pressed(), [('click', 300)])
        self.assertIn('Already done, do not do it again', str(self.asked[0]))

    async def test_two_controls_with_one_name_are_not_guessed(self):
        self.screen.items.append(Control('保存', '', BUTTON, 500, 100))
        await self.say('点击保存', 'done "两个"\n')
        self.assertEqual(self.pressed(), [])
        self.assertEqual(len(self.asked), 1)

    def beside(self, **pages):
        """Windows by title, front to back, each with its own controls."""
        self.screen.open = [(k + 1, title) for k, title in enumerate(pages)]
        inside = {k + 1: items for k, items in enumerate(pages.values())}
        self.screen.controls = lambda root: list(inside.get(root, ()))
        self.screen.items = [item for items in inside.values() for item in items]
        self.screen.root_at = lambda x, y: next((r for r, items in inside.items() if any((i.x, i.y) == (x, y) for i in items)), 1)

    def typed_into(self):
        return [(self.screen.root, c.args[0].args['text']) for c in self.deliver.call_args_list if c.args[0].verb == 'type']

    async def test_a_field_is_found_beside_a_small_window_in_front(self):
        self.beside(歌词=[Control('关闭', '', BUTTON, 900, 500)], 登记表=[Control('主题', '', EDIT, 100, 300)])
        await self.say('在 主题 里输入：周会', 'done "好"\n')
        self.assertEqual((self.asked, self.typed_into()), ([], [(2, '周会')]))

    async def test_a_field_in_two_other_windows_is_not_guessed(self):
        self.beside(歌词=[], 登记表=[Control('主题', '', EDIT, 100, 300)], 邮件=[Control('主题', '', EDIT, 100, 400)])
        await self.say('在 主题 里输入：周会', 'done "两个"\n')
        self.assertEqual((len(self.asked), self.typed_into()), (1, []))

    async def test_a_risky_button_still_asks(self):
        self.risk.return_value = ('pay', '付款')
        self.session.ask = Mock(side_effect=asyncio.CancelledError)
        with self.assertRaises(asyncio.CancelledError):
            await self.say('点击保存')
        self.assertEqual(self.pressed(), [])

    def opens_menu(self, cmd, point):
        if cmd.args.get('x') == 100 and cmd.verb == 'click':
            self.screen.open.insert(0, (7, '菜单'))
            self.screen.items = [Control('另存为', '', BUTTON, 200, 200), Control('保存', '', BUTTON, 300, 100)]
        return True

    async def test_a_turn_goes_on_after_a_menu_with_steps_that_name_their_target(self):
        self.deliver.side_effect = self.opens_menu
        await self.say('另存这个文件', 'click 100 100 "文件"\n{"verb":"click","name":"另存为"}\n', 'done "好"\n')
        self.assertEqual(self.pressed(), [('click', 100), ('click', 200)])
        self.assertEqual(len(self.asked), 2, 'one request for both clicks')

    async def test_places_of_the_old_screenshot_are_not_used_after_a_menu(self):
        self.deliver.side_effect = self.opens_menu
        await self.say('另存这个文件', 'click 100 100 "文件"\nclick 300 100 "保存"\n', 'done "好"\n')
        self.assertEqual(self.pressed(), [('click', 100)])
        self.assertIn('Skipped: an earlier action of this turn failed or changed the window', str(self.asked[1]))

    async def test_a_name_that_does_not_show_up_presses_nothing_and_ends_the_turn(self):
        self.deliver.side_effect = self.opens_menu
        await self.say('另存这个文件', 'click 100 100 "文件"\n{"verb":"click","name":"导出"}\n{"verb":"click","name":"另存为"}\n', 'done "好"\n')
        self.assertEqual(self.pressed(), [('click', 100)])
        self.assertIn('no control named', str(self.asked[1]))

    async def test_work_on_the_desktop_becomes_a_flow_without_a_model(self):
        await self.say('存一下', 'click 100 100 "文件"\nclick 300 100 "保存"\n', 'done "好"\n')
        await self.say('把刚才的操作存成流程，叫存盘')
        self.assertIn('共 2 步', self.session.done_text)
        self.deliver.reset_mock()
        self.screen.items = [Control('保存', '', BUTTON, 420, 160), Control('文件', '', BUTTON, 150, 160)]  # the window has moved
        await self.say('跑一下存盘')
        self.assertEqual(len(self.asked), 2, f'the model was asked again: {self.session.done_text} {str(self.asked[-1])[-900:]}')
        self.assertEqual(self.pressed(), [('click', 150), ('click', 420)])

    async def test_typed_text_is_kept_without_the_note_behind_it(self):
        await self.say('填备注', 'type "周五, 前" into "备注"\n', 'done "好"\n')
        steps = [step for step, _ in self.engine.executor.early]
        self.assertEqual([(s['op'], s['text'], s['field']) for s in steps], [('type', '周五, 前', '备注')])

    async def test_a_flow_that_does_not_find_its_button_hands_over(self):
        await self.say('存一下', 'click 100 100 "文件"\nclick 300 100 "保存"\n', 'done "好"\n')
        await self.say('把刚才的操作存成流程，叫存盘')
        self.deliver.reset_mock()
        self.screen.items = [Control('文件', '', BUTTON, 150, 160)]
        before = len(self.asked)
        await self.say('跑一下存盘', 'done "没找到"\n')
        self.assertEqual(self.pressed(), [('click', 150)])
        self.assertIn('停在第 2 步', str(self.asked[before]))

    async def test_a_letter_is_asked_about_every_time(self):
        self.session.settings = type(self.session.settings)(confirm=False, yieldToUser=False)
        asked, sent, tool = [], [], self.engine.executor._tools()

        async def ask(reason, detail):
            asked.append((reason, detail))
            return True
        self.session.ask = ask
        self.session.granted = {'send', 'mail'}

        def do(args):
            tool.permit('mail', f'发给 {args["draft"]}')
            sent.append(args['draft'])
            return 'Sent'
        with patch.object(tool.mail, 'do', side_effect=do):
            await self.say('把两封都发出去', '{"verb":"mail","op":"send","draft":"d1"}\n{"verb":"mail","op":"send","draft":"d2"}\n', 'done "好"\n')
        self.assertEqual((asked, sent), ([('mail', '发给 d1'), ('mail', '发给 d2')], ['d1', 'd2']))

    async def test_letters_picked_by_number_cannot_be_kept_as_a_flow(self):
        tool = self.engine.executor._tools()
        tool.words = lambda: '存附件'
        for args in ({'op': 'list'}, {'op': 'save', 'mail': 2, 'to': '桌面'}):
            tool.flow.note('mail', args, tool.flow.now(), 'ok')
        with self.assertRaisesRegex(work.OfficeError, '第几封'):
            tool.flow.op_save({'name': '附件'})

    async def test_a_drag_cannot_be_kept(self):
        tool = self.engine.executor._tools()
        tool.words = lambda: '画图'
        tool.flow.desk({'op': 'click', 'name': '笔', 'window': 'a', 'class': 'b'}, '画图')
        tool.flow.desk({'op': 'gap', 'what': '拖动'}, '画图')
        with self.assertRaisesRegex(work.OfficeError, '拖动'):
            tool.flow.op_save({'name': '画'})


class WindowTests(unittest.TestCase):
    def test_the_window_of_a_step_is_found_again(self):
        screen = Mock()
        screen.windows.return_value = [(1, 'b.txt - 记事本'), (2, '收件箱 (12) - 邮件'), (3, '计算器')]
        screen.bg._class_name.side_effect = {1: 'Notepad', 2: 'Chrome', 3: 'Frame'}.get
        self.assertEqual(byname.window(screen, 'a.txt - 记事本', 'Notepad'), 1)
        self.assertEqual(byname.window(screen, '收件箱 (3) - 邮件', 'Chrome'), 2)
        self.assertEqual(byname.window(screen, '计算器', 'Notepad'), 0, 'another kind of window')
        self.assertEqual(byname.window(screen, '画图', ''), 0)


for _name in [n for n in dir(_Runtime) if n.startswith('test_') and n not in vars(LocalTests)]:
    setattr(LocalTests, _name, None)  # shared set-up only
del _Runtime

if __name__ == '__main__':
    unittest.main()
