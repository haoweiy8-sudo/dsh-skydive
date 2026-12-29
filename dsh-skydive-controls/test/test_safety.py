"""Sending, deleting and paying: every way to trigger them has to stop at the question."""
import own_home  # noqa: F401  (first: keeps the tests out of the real memory)
import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from bar import FocusKeeper
from guard import Facts, caption_risk, facts_risk, link_risk, must_ask, risk_of
from screens import BUTTON, FakeScreen
from settings import Settings
import targets
from targets import COMBO, EDIT, SLIDER, Control, TargetError
from test_session import RuntimeTests, TargetRuntimeTests
from test_targets import Scene
import voice

del RuntimeTests  # only the base class of the one below; its own tests run elsewhere

SEND, DELETE, PAY = ('send', '发送', 's'), ('delete', '削除(D)', 'd'), ('pay', '立即支付', '')


def asks(verb, scene=None, *, title='网页 - Edge', window_class='', facts=None, **args):
    """Reason of the question, or None."""
    found = risk_of(SimpleNamespace(verb=verb, args=args), lambda x, y: (x, y), caption=lambda x, y: facts or Facts(),
                    window=lambda: (title, window_class), scene=lambda: scene or Scene())
    return found and found[0]


class CaptionTests(unittest.TestCase):
    def test_japanese_buttons(self):
        for name, reason in {'送信': 'send', '送信する': 'send', '今すぐ応募': None, '投稿する': 'send', '削除': 'delete',
                             '完全に削除(D)': 'delete',
                             'ごみ箱を空にする': 'delete', '購入する': 'pay', '注文を確定': 'pay', '支払いへ進む': 'pay', '振込': 'pay',
                             'サインアウト': 'system', '許可': 'grant', 'キャンセル': None, '送信しない': None, '削除しない': None,
                             '送信済みアイテム': None, '送信トレイ': None, '返信先': None, '検索': None, '保存': None, '電卓': None}.items():
            with self.subTest(name=name):
                self.assertEqual(caption_risk(name), reason)

    def test_a_button_is_judged_by_everything_it_carries(self):
        for facts, reason in (
                (Facts(('下一步',), 'btnSubmitOrder'), 'send'), (Facts(('',), 'deleteButton'), 'delete'),
                (Facts(('▶', '发送消息')), 'send'),
                (Facts(('继续', '立即付款')), 'pay'), (Facts(('图标',), 'pay_now'), 'pay'),
                (Facts(('是(Y)',), '6', '确认删除文件 确实要永久删除此文件吗？ 是(Y) 否(N)'), 'delete'),
                (Facts(('はい(Y)',), '', 'このファイルを削除しますか？ はい いいえ'), 'delete'),
                (Facts(('OK',), '', 'Your card will be charged ¥99 OK Cancel'), 'pay'),
                (Facts(('确定',), '', '邮件没有主题，仍要发送吗？ 确定 取消'), 'send'),
                (Facts(('确定',), '', '设置已保存 确定'), None), (Facts(('否(N)',), '', '确实要删除吗？'), None),
                (Facts(('搜索',), 'searchSubmit'), None), (Facts(('取消',), 'cancelDelete'), None), (Facts(), None)):
            with self.subTest(facts=facts):
                self.assertEqual((facts_risk(facts) or (None,))[0], reason)

    def test_links_that_act_when_opened(self):
        for url in ('https://a.example/post/12/delete', 'a.example/unsubscribe?u=1',
                    'https://a.example/x?action=delete&id=1'):
            self.assertEqual(link_risk(url)[0], 'link', url)
        for url in ('https://example.com', 'https://a.example/how-to-send-mail', 'https://a.example/sender'):
            self.assertIsNone(link_risk(url), url)


class KeyTests(unittest.TestCase):
    def test_enter_does_what_the_button_of_the_form_does(self):
        for button in (SEND, PAY):
            for verb, args in (('press', {'keys': ['enter']}), ('press', {'keys': ['Return']}),
                               ('press', {'keys': ['ENTER']}),
                               ('hotkey', {'keys': ['ctrl', 'm']}), ('type', {'text': '你好\n'}),
                               ('type', {'text': 'x\t '})):
                with self.subTest(button=button, args=args):
                    self.assertEqual(asks(verb, Scene(button), **args), button[0])
        # a delete button beside a field is not pressed by Enter
        self.assertIsNone(asks('press', Scene(DELETE), keys=['enter']))
        # unless the cursor may be on it
        self.assertEqual(asks('press', Scene(DELETE, field=None), keys=['enter']), 'delete')
        self.assertEqual(asks('press', Scene(enter=['削除']), keys=['enter']), 'delete')
        self.assertIsNone(asks('press', Scene(), keys=['enter']))

    def test_space_presses_a_button_only_outside_a_field(self):
        self.assertIsNone(asks('press', Scene(SEND), keys=['space']))
        for field in (False, None):
            self.assertEqual(asks('press', Scene(SEND, field=field), keys=['space']), 'send')

    def test_shortcuts_that_send(self):
        for keys in (['ctrl', 'enter'], ['cmd', 'return'], ['ctrl', 'shift', 'enter'], ['alt', 'enter']):
            self.assertEqual(asks('hotkey', keys=keys), 'send', keys)

    def test_delete_is_free_only_inside_a_text_field(self):
        for keys in (['delete'], ['del'], ['shift', 'delete'], ['ctrl', 'delete']):
            self.assertEqual(asks('press', Scene(field=False), keys=keys), 'delete', keys)
            self.assertEqual(asks('press', Scene(field=None), window_class='Chrome_WidgetWin_1', keys=keys), 'delete',
                             keys)
        # clears a cell, which can be undone
        self.assertIsNone(asks('press', Scene(field=None), title='表 1 - Excel', keys=['delete']))
        self.assertIsNone(asks('press', Scene(field=True), keys=['delete']))
        self.assertEqual(asks('press', Scene(field=True), keys=['shift', 'delete']), 'delete')
        self.assertEqual(asks('press', Scene(field=True), keys=['delete'], window_class='CabinetWClass'), 'delete')
        self.assertEqual(asks('hotkey', Scene(field=True), keys=['ctrl', 'd'], window_class='CabinetWClass'), 'delete')
        self.assertEqual(asks('press', Scene(field=False), keys=['#'], title='收件箱 - Gmail'), 'delete')

    def test_access_keys(self):
        self.assertEqual(asks('hotkey', Scene(DELETE), keys=['alt', 'd']), 'delete')
        self.assertIsNone(asks('hotkey', Scene(DELETE), keys=['alt', 'x']))
        for verb, args in (('press', {'keys': ['d']}), ('type', {'text': 'd'}), ('type', {'text': 'wide'})):
            self.assertEqual(asks(verb, Scene(DELETE, field=False), window_class='#32770', **args), 'delete', args)
        self.assertIsNone(asks('type', Scene(DELETE, field=True), window_class='#32770', text='wide'))

    def test_menus_explorer_and_command_lines(self):
        for keys in (['enter'], ['d'], ['space']):
            self.assertEqual(asks('press', Scene(menu=True), keys=keys), 'unnamed', keys)
        for entry, reason in (('削除(D)', 'delete'), ('開く(O)', None)):  # the highlighted entry says what Enter will do
            scene = Scene(menu=True)
            scene.entry = entry
            self.assertEqual(asks('press', scene, keys=['enter']), reason)
        self.assertEqual(asks('hotkey', keys=['ctrl', 'v'], window_class='CabinetWClass'), 'move')
        self.assertIsNone(asks('hotkey', keys=['ctrl', 'v'], window_class='Notepad'))
        self.assertEqual(asks('type', text='dir\n', window_class='ConsoleWindowClass'), 'command')

    def test_enter_in_a_web_page_without_any_readable_send_button(self):
        web = 'Chrome_WidgetWin_1'  # the send button may be a nameless icon
        for verb, args in (('press', {'keys': ['enter']}), ('type', {'text': '你好\n'})):
            self.assertEqual(asks(verb, Scene(), window_class=web, **args), 'enter')
            self.assertIsNone(asks(verb, Scene(search=True), window_class=web, **args))
            self.assertIsNone(asks(verb, Scene(), window_class='Notepad', **args))
        self.assertEqual(asks('press', Scene(field=None), window_class=web, keys=['space']), 'enter')
        self.assertEqual(asks('press', Scene(field=None), window_class=web, keys=['#']), 'delete')

    def test_a_drag_that_lets_go_on_a_button_is_a_click(self):
        self.assertEqual(asks('drag', facts=Facts(('发送',)), x1=1, y1=1, x2=2, y2=1), 'send')


def drag(raw, x1, y1, x2, y2):
    return SimpleNamespace(raw=raw, args=dict(x1=x1, y1=y1, x2=x2, y2=y2))


class DragPlanTests(unittest.TestCase):
    def setUp(self):
        self.screen = FakeScreen([Control('报告.txt', '', 50007, 100, 100), Control('归档', '', 50007, 300, 100),
                                  Control('ごみ箱', '', 50007, 500, 100), Control('音量', '', SLIDER, 100, 300)])

    def plan(self, names, *spots, layout=None):
        return targets.plan_drag(self.screen, drag('drag 0 0 0 0 ' + names, *spots), spots[:2], spots[2:], layout)

    def test_both_ends_are_named_checked_and_relocated(self):
        good = self.plan('"报告.txt" to "归档"', 100, 100, 300, 100)
        self.assertEqual((good.start.name, good.end.name, good.risk), ('报告.txt', '归档', None))
        self.assertEqual(self.plan('"报告.txt" to "归档"', 300, 100, 100, 100), good)  # swapped coordinates, right names
        with self.assertRaisesRegex(TargetError, 'was not named'):
            self.plan('', 100, 100, 300, 100)
        with self.assertRaisesRegex(TargetError, 'not "合同'):
            self.plan('"合同.txt" to "归档"', 100, 100, 300, 100)

    def test_bins_and_file_windows_need_approval(self):
        self.assertEqual(self.plan('"报告.txt" to "ごみ箱"', 100, 100, 500, 100).risk[0], 'delete')
        self.screen.files = True
        self.assertEqual(self.plan('"报告.txt" to "归档"', 100, 100, 300, 100).risk[0], 'move')

    def test_a_thing_lands_in_the_free_space_of_an_area_and_not_on_its_title(self):
        text = targets.TEXT
        self.screen.items = [Control('任务A', '', text, 100, 100), Control('已完成', '', text, 500, 450),
                             Control('ごみ箱', '', text, 900, 450)]
        plan = self.plan('"任务A" to "已完成"', 100, 100, 610, 540)
        self.assertEqual((plan.end.name, plan.end.x, plan.end.y, plan.risk), ('已完成', 610, 540, None))
        plan = self.plan('"任务A" to "已完成"', 100, 100, 880, 540)  # under another title: go to the named one
        self.assertEqual((plan.end.x, plan.end.y, plan.risk), (500, 450, None))
        self.assertEqual(self.plan('"任务A" to "ごみ箱"', 100, 100, 880, 540).risk[0], 'delete')

    def test_a_slider_is_dragged_to_a_position(self):
        plan = self.plan('"音量"', 100, 300, 180, 300)
        self.assertEqual((plan.start.name, plan.end.x, plan.end.y, plan.risk), ('音量', 180, 300, None))


class MovedWindowTests(unittest.TestCase):
    def test_a_window_that_moved_or_was_covered_since_the_screenshot(self):
        screen = FakeScreen()
        screen.boxes = [(1, (0, 0, 500, 500))]
        before = screen.layout()
        self.assertEqual(targets.same_place(screen, before, 10, 10), 1)
        self.assertEqual(targets.same_place(screen, None, 10, 10), 1)
        screen.boxes = [(1, (50, 0, 550, 500))]
        with self.assertRaisesRegex(TargetError, 'has moved'):
            targets.same_place(screen, before, 10, 10)
        screen.open = [(9, '弹窗'), (1, '窗口')]
        with self.assertRaisesRegex(TargetError, 'another window'):
            targets.same_place(screen, before, 10, 10)
        # A see-through strip in front (a clock widget, say) is no obstacle while it stays; behind a solid one lay
        # something unseen.
        strip = (5, (0, 0, 500, 40))
        screen.open, screen.boxes = [(1, '窗口')], [strip, *before]
        self.assertEqual(targets.same_place(screen, [strip, *before], 10, 10), 1)
        self.assertEqual(targets.same_place(screen, before, 10, 10), 1)
        screen.boxes = before
        with self.assertRaisesRegex(TargetError, 'another window'):
            targets.same_place(screen, [strip, *before], 10, 10)
        self.assertEqual(targets.same_place(screen, [strip, *before], 10, 100), 1)
        screen.open, screen.boxes, screen.dialog = [(1, '窗口')], before, '另存为'
        with self.assertRaisesRegex(TargetError, '另存为'):
            targets.same_place(screen, before, 10, 10)

    def test_text_reaches_a_page_only_through_one_of_its_fields(self):
        page = FakeScreen([Control('正文', '', EDIT, 100, 100), Control('地址和搜索栏', '', EDIT, 100, 20)],
                          windows=((1, '邮件 - Edge'),))
        page.web = True
        self.assertEqual(targets.plan_typing(page, 'e', '邮件 - Edge').field.name, '正文')  # the only field
        self.assertEqual(targets.plan_typing(page, 'e', '正文').field.name, '正文')  # by its name, without an earlier click
        page.items.append(Control('主题', '', EDIT, 100, 60))
        with self.assertRaisesRegex(TargetError, '"正文", "主题"'):
            targets.plan_typing(page, 'e', '邮件 - Edge')
        page.field = (1, 100, 60)
        self.assertIsNone(targets.plan_typing(page, 'e', '邮件 - Edge').field)  # the field clicked before
        self.assertIn('its text fields: "正文", "主题"', targets.typing_facts(page))

    def test_wheel_steps(self):
        self.assertEqual([targets.notches(n) for n in (0, 4, -4, 300, -600, 9999)], [0, 1, -1, 3, -6, 15])


class FocusTests(unittest.TestCase):
    def test_the_bar_takes_the_keyboard_back_only_from_the_programs_it_operates(self):
        now = [False, False]
        keeper = FocusKeeper(lambda: tuple(now))
        self.assertFalse(keeper.step(True, True))   # never had it
        now[:] = [True, False]
        self.assertFalse(keeper.step(True, True))   # has it
        now[:] = [False, False]
        self.assertTrue(keeper.step(True, True))    # an app grabbed it
        now[:] = [False, True]
        self.assertFalse(keeper.step(True, True))   # the user clicked elsewhere
        now[:] = [False, False]
        self.assertFalse(keeper.step(True, True))   # and that stays so
        for working, enabled in ((False, True), (True, False)):
            now[:] = [True, False]
            keeper.step(True, True)
            now[:] = [False, False]
            self.assertFalse(keeper.step(working, enabled))


class SafeRuntimeTests(TargetRuntimeTests):
    """The same questions, asked by the running app before anything reaches Windows."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.session.settings = Settings(actionSpeed='fast', yieldToUser=False)
        self.screen.keypad, self.screen.items, self.screen.root = False, [Control('保存', '', BUTTON, 100, 100)], 1

    async def refused(self, *replies):
        """Run until the question, say no, and check that nothing was pressed."""
        self.replies, self.session.prompt = list(replies), None
        self.deliver.reset_mock()
        task = asyncio.create_task(self.session.perform(self.engine, '做这件事'))
        await self.approve(False)
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(task, 5)
        self.assertEqual(self.deliver.call_count, 0)
        await self.engine.stop_current('user_stop')
        return self.prompt['reason']

    async def test_an_unnamed_control_is_never_pressed_without_asking(self):
        self.screen.items = [Control('', '', BUTTON, 100, 100), Control('保存', '', BUTTON, 300, 100)]
        self.assertEqual(await self.refused('click 100 100 "发送图标"\n', 'click 100 100 "发送图标"\n'), 'send')

    async def test_an_unnamed_control_is_pressed_after_a_yes_and_asked_about_once(self):
        self.screen.items = [Control('', '', BUTTON, 100, 100), Control('保存', '', BUTTON, 300, 100)]
        self.replies = ['click 100 100 "发送图标"\n'] * 3 + ['done "好了"\n']
        task = asyncio.create_task(self.session.perform(self.engine, '点图标'))
        await self.approve(True)
        await self.until(lambda: self.deliver.call_count == 2, 8)
        self.assertIsNone(self.session.prompt)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    async def through(self, request, *replies):
        """Run the user's request without a question; what was pressed, and what the model was told."""
        self.replies, self.session.prompt, self.session.goal = [*replies, 'done "好了"\n'], None, request
        self.deliver.reset_mock()
        self.asked.clear()
        task = asyncio.create_task(self.session.perform(self.engine, request))
        await self.until(lambda: self.session.prompt or not self.replies or task.done(), 8)
        self.assertIsNone(self.session.prompt, request)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await self.engine.stop_current('user_stop')
        return self.deliver.call_count, ' '.join(map(str, self.asked))

    async def test_what_the_user_asked_for_is_done_without_another_question(self):
        self.screen.items = [Control('发送', '', BUTTON, 100, 100)]
        self.assertEqual((await self.through('给张三发消息说我晚点到', 'click 100 100 "发送"\n'))[0], 1)
        for request in ('写一封邮件给老板', '写好回复，先不要发送', '总结他发给我的文件'):
            self.session.goal = request
            self.assertEqual(await self.refused('click 100 100 "发送"\n'), 'send', request)

    async def test_payment_and_deletion_ask_even_when_the_user_asked_for_them(self):
        for request, name, reason in (('帮我付款', '立即支付', 'pay'), ('把这封邮件删掉', '删除', 'delete'), ('重启电脑', '重启', 'system'),
                                      ('登录一下', '授权', 'grant')):
            self.screen.items, self.session.goal = [Control(name, '', BUTTON, 100, 100)], request
            self.assertEqual(await self.refused(f'click 100 100 "{name}"\n'), reason, request)

    async def test_emptying_the_recycle_bin_always_asks(self):
        self.screen.open = [(1, 'ごみ箱')]
        for request in ('清空回收站', '把回收站里的文件都删掉'):
            for name in ('清空回收站', 'ごみ箱を空にする', 'Empty Recycle Bin'):
                self.screen.items, self.session.goal = [Control(name, '', BUTTON, 100, 100)], request
                self.assertEqual(await self.refused(f'click 100 100 "{name}"\n'), 'delete', (request, name))
        # deleting a file there is for good, unlike in an ordinary folder
        self.assertTrue(must_ask('delete', '报告.txt', '删掉报告', 'ごみ箱', 'CabinetWClass'))
        self.assertFalse(must_ask('delete', '报告.txt', '删掉报告', '下载', 'CabinetWClass'))

    async def test_a_word_alone_and_a_statement_are_no_approval(self):
        for request, asks in (('删除。', True), ('把它删掉吧', True), ('全部删除', True), ('嗯，删了', True), ('删除下载里的旧截图', False), ('把桌面的 a.txt 删掉', False), ('清理一下下载文件夹', False)):
            self.assertEqual(must_ask('delete', 'a.txt', request, '下载', 'CabinetWClass'), asks, request)
        for request, asks in (('发送了。', True), ('邮件发送了吗？', True), ('消息已经发出去了', True), ('为什么没有发送', True), ('发送', False), ('把文件发给小王', False), ('写好了就发给老板', False),
                              ('上次发了，这次再发给小李一遍', False), ('回复他说收到了', False)):
            self.assertEqual(must_ask('send', '发送', request), asks, request)

    async def test_an_icon_without_a_name_is_pressed_when_the_model_says_what_it_does(self):
        self.screen.items = [Control('', '', BUTTON, 100, 100), Control('保存', '', BUTTON, 300, 100)]
        self.assertEqual((await self.through('翻到下一页', *['click 100 100 "下一页图标"\n'] * 2))[0], 1)
        pressed, told = await self.through('点一下', 'click 100 100 "图标"\n', 'click 101 100 "这个按钮"\n')
        self.assertEqual(pressed, 0)
        self.assertIn('say what pressing it does', told)
        self.assertEqual(await self.refused(*['click 100 100 "垃圾桶图标"\n'] * 2), 'delete')

    async def test_the_model_does_not_ask_about_ordinary_steps(self):
        _, told = await self.through('缩小 DSH', '{"verb":"confirm","text":"要缩小的是 DSH NEXT 窗口吗"}\n')
        self.assertIn('do this by yourself', told)
        self.assertEqual(await self.refused('{"verb":"confirm","text":"覆盖原文件"}\n'), 'model')

    async def test_it_closes_itself_only_at_the_users_word(self):
        for request, leave in (('你怎么还不能关掉你自己啊', 'now'), ('打开这个网页', None)):
            self.session.leave = None
            _, told = await self.through(request, '{"verb":"close_self"}\n')
            self.assertEqual(self.session.leave, leave, request)
        self.assertIn('only the user can ask', told)
        self.assertIn('you CAN close it', voice.WINDOWS_RULES)

    async def test_a_thing_is_circled_where_its_text_really_is(self):
        self.session.notes = Mock()
        self.screen.places = {'立即支付': (((184, 302, 193, 315), BUTTON, 'B1'), 1), '重复': (None, 3)}
        pressed, _ = await self.through('把支付按钮圈出来', '{"verb":"mark","text":"立即支付","x":100,"y":90,"color":"red"}\n')
        self.assertEqual(pressed, 0)  # pointing at a button is not pressing it, and needs no question
        cmd, same_place = self.session.notes.show.call_args[0]
        xs, ys = zip(*(same_place(x, y) for x, y in cmd.args['points']))
        self.assertTrue(min(xs) < 184 and max(xs) > 193 and min(ys) < 302 and max(ys) > 315 and max(ys) - min(ys) < 30)
        self.session.notes.reset_mock()
        _, told = await self.through('圈一下', '{"verb":"mark","text":"重复"}\n')
        self.assertIn('3 times', told)
        self.session.notes.show.assert_not_called()

    async def test_text_in_a_picture_is_circled_with_a_magnified_look(self):
        self.session.notes = Mock()
        with patch.object(voice.marking, 'close_up', return_value=(b'JPEG', (100, 100, 280, 212))), \
                patch.object(voice.marking, 'from_close_up', return_value=(140, 140, 150, 153)) as back:
            _, told = await self.through('圈出图片里的 2', '{"verb":"mark","text":"2","x":100,"y":90}\n',
                                         '{"verb":"mark","text":"2","x":100,"y":90,"zoom":[22,35,28,48]}\n')
        self.assertEqual(told.count('data:image/jpeg;base64,SlBFRw=='), 1)  # sent once, not kept in the history
        back.assert_called_once_with([22, 35, 28, 48], (100, 100, 280, 212))
        self.session.notes.show.assert_called_once()

    async def test_a_ring_by_eye_is_sent_back_once_when_something_is_to_be_circled(self):
        self.session.notes = Mock()
        ellipse = 'ellipse 100 90 20 12 0 color=red width=5\n'
        _, told = await self.through('把二圈一下', ellipse, ellipse)
        self.assertIn('finds its exact place', told)
        self.session.notes.show.assert_called_once()
        self.session.notes.reset_mock()
        await self.through('在屏幕上画一朵花', ellipse)
        self.session.notes.show.assert_called_once()

    async def test_windows_are_arranged_without_a_question(self):
        await self.through('缩小 DSH', '{"verb":"window","action":"minimize","text":"DSH NEXT"}\n')
        self.assertEqual(self.screen.arranged, (('minimize', 'DSH NEXT'),))
        _, told = await self.through('缩小它', '{"verb":"window","action":"minimize","text":"没有"}\n')
        self.assertIn('no window is called', told)

    async def test_drags_ask_when_they_delete_but_not_when_they_only_move(self):
        self.screen.items = [Control('报告.txt', '', 50007, 100, 100), Control('ごみ箱', '', 50007, 300, 100)]
        self.assertEqual(await self.refused('drag 100 100 300 100 "报告.txt" to "ごみ箱"\n'), 'delete')
        self.assertEqual((await self.through('画一条线', 'stroke 500 300 600 300 700 400\n'))[0], 1)

    async def test_a_drag_without_effect_is_not_repeated_forever(self):
        # not the real mouse, which its user may be moving
        self.enterContext(patch('targets.mouse_spot', return_value=(5, 5)))
        self.screen.items = [Control('任务A', '', 50007, 100, 100), Control('已完成', '', 50007, 300, 100)]
        self.replies = ['drag 100 100 300 100 "任务A" to "已完成"\n', 'drag 101 100 300 101 "任务A" to "已完成"\n'] * 3
        task = asyncio.create_task(self.session.perform(self.engine, '拖过去'))
        await self.until(lambda: any('already tried 3 times' in str(a) for a in self.asked), 10)
        self.assertEqual(self.deliver.call_count, 3)
        told = ' '.join(map(str, self.asked))
        self.assertIn('selected text on the page', told)
        self.assertNotIn('mouse moved meanwhile', told)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    async def test_a_drag_tells_the_model_when_the_users_mouse_moved(self):
        self.screen.items = [Control('任务A', '', 50007, 100, 100), Control('已完成', '', 50007, 300, 100)]
        self.replies = ['drag 100 100 300 100 "任务A" to "已完成"\n', 'done "好了"\n']
        with patch('targets.mouse_spot', side_effect=[(5, 5), (9, 9)]):
            task = asyncio.create_task(self.session.perform(self.engine, '拖过去'))
            await self.until(lambda: any('mouse moved meanwhile' in str(a) for a in self.asked), 10)
        self.assertEqual(self.deliver.call_count, 1)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    async def test_links_that_act_ask_first(self):
        with patch('os.startfile', side_effect=AssertionError('opened')), patch('webbrowser.open',
                side_effect=AssertionError('opened')):
            self.assertEqual(await self.refused('open_url "https://a.example/item/3/delete"\n'), 'link')

    async def seen(self, reply, *, then='noop\n'):
        """Run one reply and return what the model was told afterwards."""
        self.replies = [reply, then]
        self.asked.clear()
        self.deliver.reset_mock()
        task = asyncio.create_task(self.session.perform(self.engine, '做这件事'))
        await self.until(lambda: len(self.asked) >= 2, 5)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await self.engine.stop_current('user_stop')
        return str(self.asked[1])

    async def test_a_window_that_appears_over_the_target_receives_nothing(self):
        self.screen.boxes = [(1, (0, 0, 1000, 600))]
        real = voice.windows_now

        def popup(engine):
            layout = real(engine)
            self.screen.open = [(7, '更新提示'), (1, '电卓')]
            return layout
        for reply in ('click 100 100 "保存"\n', 'drag 100 100 300 100 "保存" to "保存"\n', 'scroll 100 100 0 300\n'):
            with self.subTest(reply=reply), patch.object(voice, 'windows_now', side_effect=popup):
                self.assertIn('another window is at that point', await self.seen(reply))
                self.assertEqual(self.deliver.call_count, 0)
            self.screen.open = [(1, '电卓')]

    async def test_a_waiting_dialog_blocks_typing_behind_it(self):
        self.screen.dialog = '另存为'
        self.assertIn('另存为', await self.seen('type "你好" into "電卓"\n'))
        self.assertEqual(self.deliver.call_count, 0)

    async def test_text_is_never_typed_into_a_password_field(self):
        self.screen.password = True
        self.assertIn('password field', await self.seen('type "hunter2" into "電卓"\n'))
        self.assertEqual(self.deliver.call_count, 0)

    async def test_scroll_direction_distance_and_position(self):
        with patch.object(self.screen, 'scroll_state', side_effect=[(0, -1), (10, -1), (30, -1), (30, -1)]):
            self.assertIn('scrolled from 0% to 30%', await self.seen('scroll 500 300 0 300\n'))
        sent = self.deliver.call_args.args[0]
        self.assertEqual((sent.verb, sent.args['dy']), ('scroll', -3))  # three notches; Windows counts down as negative
        for kind in (SLIDER, COMBO):
            self.screen.items = [Control('音量', '', kind, 500, 300)]
            self.assertIn('would change the value', await self.seen('scroll 500 300 0 300\n'))
            self.assertEqual(self.deliver.call_count, 0)

    async def test_typed_text_is_read_back(self):
        self.screen.root = 1
        with patch.object(self.screen, 'field_text', side_effect=['', *['12'] * 40]):
            self.assertIn('does not contain the typed text', await self.seen('type "三月报告" into "電卓"\n'))
        with patch.object(self.screen, 'field_text', side_effect=['', '', '三月报告']):
            self.assertIn('the field now ends with', await self.seen('type "三月报告" into "電卓"\n'))

    async def test_the_model_is_told_which_windows_take_text_without_keeping_it(self):
        self.replies = ['done "ok"\n']
        await self.session.perform(self.engine, '写点东西', source='text')
        self.assertIn('Windows on the screen that', str(self.asked[0]))
        self.assertNotIn('Windows on the screen that', str(self.engine.memory.messages()))


for name in dir(TargetRuntimeTests):  # inherited cases already run in test_session
    if name.startswith('test_') and name not in SafeRuntimeTests.__dict__:
        setattr(SafeRuntimeTests, name, None)
del TargetRuntimeTests

if __name__ == '__main__':
    unittest.main()
