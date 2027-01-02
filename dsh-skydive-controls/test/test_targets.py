"""Names of controls, relocating a click and choosing how typed text is delivered."""
import own_home  # noqa: F401  (first: keeps the tests out of the real memory)
import unittest
from types import SimpleNamespace

from guard import risk_of
from screens import BUTTON, FakeScreen, keypad
from skydive_agent.actions.parser import parse_action_line
from targets import (EDIT, Control, TargetError, aim, click_label, field_elsewhere, model_point, on_screen_keys, plan_press, plan_typing,
                     same,
                     similar, typed)
import voice


def button(name, x=100, y=100, ident='', kind=BUTTON):
    return Control(name, ident, kind, x, y)


class NameTests(unittest.TestCase):
    def test_symbols_match_their_localized_names(self):
        for label, name in (('+', 'プラス'), ('×', '乗算'), ('*', '乘以'), ('=', '等号'), ('=', 'Equals'), ('加号', 'プラス'),
                            ('7', '七'), ('.', '小数点'), ('发送', '发送(S)'), ('Save', 'save…'), ('C', 'クリア'), ('等号按钮', '等号')):
            self.assertTrue(same(label, button(name)), (label, name))
        self.assertTrue(same('=', button('結果', ident='equalButton')))

    def test_different_controls_never_match(self):
        for label, name in (('2', 'プラス'), ('7', '乗算'), ('+', 'メモリ加算'), ('2', '2 乗'), ('C', '入力のクリア'), ('保存', '不保存'),
                            ('删除', '取消删除'), ('Send', "Don't send"), ('OK', 'Book'), ('发送', '发送文件设置说明' * 3 + '取消')):
            self.assertFalse(same(label, button(name)) or similar(label, button(name)), (label, name))

    def test_part_of_a_longer_name_is_enough_at_the_point(self):
        for label, name in (('提交订单', '提交订单 ¥25'), ('Settings', 'Open Settings'), ('收件箱', '收件箱，3 封未读')):
            self.assertTrue(similar(label, button(name)), (label, name))

    def test_labels_are_read_from_real_command_lines(self):
        for line, label in (('click 1 2 "发送"', '发送'), ('click 1 2 “Save As”', 'Save As'),
                            ('click 1 2 right "图片 1"', '图片 1'),
                            ('click 1 2 left', ''), ('click 1 2', ''),
                            ('double_click 1 2 "Report.docx"', 'Report.docx'),
                            ('{"verb":"click","x":1,"y":2,"label":"×"}', '×'), ('click 1 2 "+"', '+')):
            self.assertEqual(click_label(parse_action_line(line)), label, line)

    def test_typing_target_is_read_from_real_command_lines(self):
        for line, wanted in (('type "12+7=" into "電卓"', ('12+7=', '電卓')), ('type "a into b"', ('a into b', '')),
                             ('type "x\\ny" into "记事本"', ('x\ny', '记事本')), ('type "hello"', ('hello', '')),
                             ('{"verb":"type","text":"hi","into":"微信"}', ('hi', '微信'))):
            self.assertEqual(typed(parse_action_line(line)), wanted, line)


class AimTests(unittest.TestCase):
    def test_match_mismatch_missing_and_ambiguous(self):
        screen = FakeScreen(keypad())
        self.assertFalse(aim(screen, '7', 100, 100).moved)
        moved = aim(screen, '2', 220, 180)  # the point is "+"
        self.assertEqual((moved.moved, moved.control.name, moved.control.x, moved.control.y), (True, '2', 140, 180))
        with self.assertRaisesRegex(TargetError, 'that point is "7", not "发送"'):
            aim(screen, '发送', 100, 100)
        screen.items += [button('更多', 300, 300), button('更多', 300, 340)]
        with self.assertRaisesRegex(TargetError, '2 controls here are named'):
            aim(screen, '更多', 100, 100)
        self.assertEqual(aim(screen, '更多', 300, 340).control.y, 340)

    def test_unnamed_controls_are_pressed_only_when_repeated(self):
        screen = FakeScreen([button('')])
        with self.assertRaises(TargetError) as caught:
            aim(screen, '播放', 100, 100)
        self.assertEqual(caught.exception.unnamed, 1)
        self.assertFalse(aim(screen, '播放', 100, 100, blind={1}).checked)

    def test_a_named_field_is_checked_too(self):
        screen = FakeScreen([button('用户名', kind=EDIT)])
        with self.assertRaises(TargetError):
            aim(screen, '密码', 100, 100)
        self.assertTrue(aim(screen, '', 100, 100).control.edit)

    def test_a_covered_control_is_not_used(self):
        screen = FakeScreen([button('取消'), button('保存', 104, 100)])  # "取消" is on top at the centre of "保存"
        with self.assertRaises(TargetError):
            aim(screen, '保存', 100, 100)

    def test_physical_points_map_back(self):
        self.assertEqual(model_point(lambda x, y: (x * 2 + 10, y * 1.5), 410, 300), (200, 200))


class TypingTests(unittest.TestCase):
    def test_keys_spell_the_text(self):
        def spell(text):
            return [item.ident.replace('Button', '') for item in on_screen_keys(text, keypad())]
        self.assertEqual(spell('12 + 7 ='), ['num1', 'num2', 'plus', 'num7', 'equal'])
        self.assertEqual(spell('1,250×3.5\n'),
                         ['num1', 'num2', 'num5', 'num0', 'multiply', 'num3', 'decimalSeparator', 'num5', 'equal'])
        self.assertEqual(spell('7=\n'), ['num7', 'equal'])

    def test_text_without_matching_keys_is_refused_before_anything_is_pressed(self):
        for text in ('12 apples', '你好', 'f(1,2)', '', '1' * 65, '1/2'):
            with self.assertRaises(TargetError, msg=text):
                on_screen_keys(text, keypad())
        with self.assertRaises(TargetError):  # a page list is not a keypad
            on_screen_keys('2', [button(str(n), n * 40) for n in range(1, 6)])
        with self.assertRaises(TargetError):  # never a control that sends, pays or deletes
            on_screen_keys('1=', [*keypad()[:-1], button('发送', 220, 220, 'equalButton')])

    def test_the_window_is_never_guessed(self):
        screen = FakeScreen(windows=((1, '记事本'), (2, '电子邮件 - 草稿')))
        with self.assertRaisesRegex(TargetError, 'which window.*on the screen: "记事本"'):
            plan_typing(screen, '你好')
        self.assertEqual(plan_typing(screen, '你好', '电子邮件').root, 2)
        self.assertEqual(plan_typing(screen, '你好', opened=True).root, 1)
        with self.assertRaises(TargetError):
            plan_typing(screen, '你好', '微信')
        screen.open += [(3, '电子邮件 - 收件箱')]
        with self.assertRaisesRegex(TargetError, 'several windows'):
            plan_typing(screen, '你好', '电子邮件')

    def test_a_named_field_in_the_current_window_is_selected_first(self):
        screen = FakeScreen([button('标题', kind=EDIT)], root=1)
        self.assertEqual(plan_typing(screen, '你好', '标题').field.name, '标题')

    def test_a_field_is_not_mistaken_for_a_window_with_its_name_in_the_title(self):
        def form(*names): return [Control(name, '', EDIT, 100, 60 * k + 60) for k, name in enumerate(names)]

        def desk(root=0, **pages):
            """Windows by title, front to back, each with its own fields; the first field of window 1 was filled last."""
            screen = FakeScreen(windows=tuple((k + 1, title) for k, title in enumerate(pages)), root=root)
            inside = {k + 1: fields for k, fields in enumerate(pages.values())}
            screen.web, screen.field, screen.controls = True, (1, 100, 60), lambda r: list(inside[r])
            return screen

        def goes(screen, into, **more):
            plan = plan_typing(screen, '三楼', into, **more)
            return plan.root, plan.field and plan.field.name
        room = form('主题', '会议室')
        for root in (0, 1):
            self.assertEqual(goes(desk(root, 会议室预订=room), '会议室'), (1, '会议室'))
            self.assertEqual(goes(desk(root, 会议室=room), '会议室'), (1, '会议室'))  # the page is called just the same
            self.assertEqual(goes(desk(root, 会议室预订=room), '会议室预订'), (1, None))  # the window, by its title
            self.assertEqual(goes(desk(root, 会议室预订=room), '预订'), (1, None))  # a part of the title, no such field
        # The title of another window holds the name of a field of the window that is worked in, and the other way round.
        self.assertEqual(goes(desk(1, 登记=room, 会议室说明=form('正文')), '会议室'), (1, '会议室'))
        self.assertEqual(goes(desk(1, 表格=form('单元格'), 会议室预订=room), '会议室'), (2, '会议室'))
        self.assertEqual(goes(desk(1, 登记=room, 会议室=form('正文')), '会议室'), (2, '正文'))  # a whole title counts first
        # Two windows with the name in the title do not matter when a field is meant.
        self.assertEqual(goes(desk(1, 会议室预订=room, 会议室说明=form('正文')), '会议室'), (1, '会议室'))
        with self.assertRaisesRegex(TargetError, '2 text fields are named "会议室"'):
            goes(desk(1, 会议室预订=form('主题', '会议室', '会议室')), '会议室')
        # A developer's identifier or a longer name is not enough to pass over a window.
        screen = desk(1, 会议室预订=[Control('主题', '会议室', EDIT, 100, 60), Control('会议室备注', '', EDIT, 100, 120)])
        self.assertEqual(goes(screen, '会议室'), (1, None))
        # Scrolled out of view, in a window whose title has the name.
        screen = desk(1, 会议室预订=form('主题'))
        seen = form('主题')
        screen.controls = lambda r: list(seen)
        screen.reveal = lambda r, name: name == '会议室' and not seen.append(Control('会议室', '', EDIT, 100, 400))
        plan = plan_typing(screen, '三楼', '会议室')
        self.assertEqual((plan.field.name, plan.scrolled), ('会议室', True))

    def test_a_field_beside_the_window_in_front(self):
        def find(name='主题', hidden=(), **pages):
            screen = FakeScreen(windows=tuple((k + 1, title) for k, title in enumerate(pages)))
            inside = {k + 1: [Control(n, '', EDIT, 100, 60 * j) for j, n in enumerate(names)] for k, names in enumerate(pages.values())}
            screen.controls = lambda root: inside[root]
            screen.visible = lambda: [title for title in pages if title not in hidden]
            return field_elsewhere(screen, name, 1)
        self.assertEqual(find(歌词=[], 登记=['主题', '会议室']), 2)
        self.assertEqual(find(表格=['主题'], 登记=['主题']), 0, 'the window in front has it')
        self.assertEqual(find(歌词=[], 登记=['主题'], 邮件=['主题']), 0, 'two windows')
        self.assertEqual(find(歌词=[], 登记=['主题', '主题']), 0, 'two fields')
        self.assertEqual(find(歌词=[], 登记=['主题说明']), 0, 'only a longer name')
        self.assertEqual(find(歌词=[], 登记=['主题'], hidden=('登记',)), 0, 'covered by other windows')
        self.assertEqual(find(歌词=[], 登记=['主题'], 主题讨论=[]), 0, 'a window may be meant by its title')

    def test_single_key_presses_on_a_keypad(self):
        screen = FakeScreen(keypad(), keypad=True, root=1)
        self.assertEqual([k.name for k in plan_press(screen, ['enter']).keys], ['等号'])
        with self.assertRaises(TargetError):
            plan_press(screen, ['ctrl', 'c'])


class Scene:
    """A window that receives keys: whether the cursor is in a field, its buttons, what Enter would press."""
    def __init__(self, *risky, field=True, enter=(), menu=False, search=False):
        self.buttons, self.field, self.enter, self.menu, self.search = risky, field, enter, menu, search
    def searching(self): return self.search
    def in_field(self): return self.field
    def in_menu(self): return self.menu
    entry = ''  # the highlighted entry of the open menu
    def menu_entry(self): return self.entry
    def pressed_by_enter(self): return list(self.enter)
    def risky(self): return list(self.buttons)


class EnterTests(unittest.TestCase):
    def test_enter_and_space_on_a_risky_button_ask_first(self):
        def risk(verb, **args):
            return risk_of(SimpleNamespace(verb=verb, args=args), None, window=lambda: ('确认', '#32770'),
                           scene=lambda: Scene(enter=['删除']))
        for verb, args in (('press', {'keys': ['enter']}), ('press', {'keys': ['space']}), ('type', {'text': 'x\n'})):
            self.assertEqual(risk(verb, **args)[0], 'delete', (verb, args))
        self.assertIsNone(risk('type', text='x'))


class PromptTests(unittest.TestCase):
    def test_the_model_is_told_to_type_first_and_to_name_targets(self):
        from skydive_agent.agent.prompts import SHARED_SYSTEM_PROMPT
        prompt = voice.windows_prompt(SHARED_SYSTEM_PROMPT) + voice.WINDOWS_RULES
        for part in ('click X Y "visible label"', 'type "text" into "window title"', 'Prefer the keyboard',
                     'at most 12 action lines'):
            self.assertIn(part, prompt)
        for leaked in ('calculator', '12+7', '电卓', '電卓', '=19'):  # general rules, nothing about one task
            self.assertNotIn(leaked, voice.BATCH_RULE + voice.WINDOWS_RULES)


if __name__ == '__main__':
    unittest.main()
