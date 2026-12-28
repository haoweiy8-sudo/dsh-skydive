"""Taskbar buttons: names, the window behind a button, and that a click there really does something."""
import asyncio
import unittest
from unittest.mock import Mock, patch

from screens import BUTTON, FakeScreen
from targets import Control, TargetError, aim, same
from taskbar import Taskbar, app_name, called, choose
from test_session import TargetRuntimeTests

WECHAT = r'{6D809377-6AF0-444B-8957-A3773F02200E}\Tencent\Weixin\Weixin.exe'
STORE = 'Microsoft.WindowsStore_8wekyb3d8bbwe!App'


def app(name, ident, x=100):
    return Control(app_name(name), 'Appid: ' + ident, BUTTON, x, 100)


class NameTests(unittest.TestCase):
    def test_the_state_of_an_app_is_not_part_of_its_name(self):
        for full, name in (('微信 - 1 个运行窗口 已固定', '微信'), ('Microsoft Store 已固定', 'Microsoft Store'),
                           ('Skydive - 1 个运行窗口', 'Skydive'),
                           ('Outlook pinned', 'Outlook'), ('Edge - 2 running windows pinned', 'Edge'),
                           ('電卓 - 1 実行中のウィンドウ', '電卓'),
                           ('Visual Studio Code - Insiders', 'Visual Studio Code - Insiders')):
            self.assertEqual(app_name(full), name)

    def test_usual_names_reach_the_button_and_other_apps_do_not(self):
        for label, name in (('微信', '微信'), ('WeChat', '微信'), ('微信 - 1 个运行窗口 已固定', '微信'), ('Edge', 'Microsoft Edge'),
                            ('浏览器', 'Microsoft Edge'),
                            ('File Explorer', '文件资源管理器'), ('DSH Next', 'DSH NEXT')):
            self.assertTrue(called(label, name), (label, name))
        for label, name in (('微信', '微信输入法'), ('Edge', 'Gemini'), ('', '微信'), ('Claude', 'ChatGPT')):
            self.assertFalse(called(label, name), (label, name))
        self.assertTrue(same('音量', Control('音量 扬声器: 18%', 'SystemTrayIcon', BUTTON)))
        self.assertFalse(same('音', Control('音量 扬声器: 18%', 'SystemTrayIcon', BUTTON)))

    def test_a_click_beside_the_icon_still_reaches_the_named_app(self):
        screen = FakeScreen([app('微信 - 1 个运行窗口 已固定', WECHAT), app('Gemini 已固定', 'com.google.gemini.windows', 155)])
        found = aim(screen, 'WeChat', 155, 100)
        self.assertEqual((found.control.name, found.control.x, found.moved), ('微信', 100, True))
        with self.assertRaises(TargetError):
            aim(screen, 'Outlook', 155, 100)


class WindowTests(unittest.TestCase):
    windows = [(1, 'MSEdge', '', r'C:\\Edge\\msedge.exe', 'Chrome_WidgetWin_1'),
               (2, '', 'Claude_x!Claude', r'C:\\a\\claude.exe', 'Chrome_WidgetWin_1'),
               (3, '', '', r'C:\\Program Files\\Tencent\\Weixin\\Weixin.exe', 'Qt'),
               (4, '', '', r'C:\\Windows\\explorer.exe', 'CabinetWClass'),
               (5, '', '', r'C:\\DSH\\DSH NEXT.exe', 'Chrome_WidgetWin_1'),
               (6, 'MSEdge', '', r'C:\\Edge\\msedge.exe', 'Chrome_WidgetWin_1'),
               (7, 'Some.PWA', '', r'C:\\DSH\\DSH NEXT.exe', 'Chrome_WidgetWin_1'),
               (8, '', '', r'C:\\Windows\\explorer.exe', 'Progman')]
    windows = [(*w[:3], w[3].replace('\\\\', '\\'), w[4]) for w in windows]

    def test_each_kind_of_button_finds_its_own_windows_only(self):
        folder = lambda guid: r'C:\Program Files'
        for ident, name, expected in (('MSEdge', 'Microsoft Edge', [1, 6]), ('Claude_x!Claude', 'Claude', [2]),
                                      (WECHAT, '微信', [3]),
                                      ('Microsoft.Windows.Explorer', '文件资源管理器', [4]),
                                      ('electron.app.DSH NEXT', 'DSH NEXT', [5]), (STORE, 'Microsoft Store', [])):
            self.assertEqual(choose(self.windows, ident, name, folder=folder), expected, ident)


class PressTests(unittest.TestCase):
    def setUp(self):
        self.bar = Taskbar(Mock(**{'_window_title.side_effect': lambda h: f'w{h}'}))
        self.bar.app_windows = Mock(return_value=[1])
        self.bar.in_front = Mock(return_value=False)
        self.bar.raise_window = Mock(return_value=True)
        self.bar._start = Mock()

    def test_a_running_app_comes_to_the_front_and_is_never_minimised(self):
        self.assertIn('brought "w1" to the front', self.bar.press(app('A', 'a')))
        self.bar.in_front.return_value = True
        self.assertIn('already in front', self.bar.press(app('A', 'a')))
        self.assertEqual({c.args for c in self.bar.raise_window.call_args_list}, {(1,)})
        self.bar._start.assert_not_called()

    def test_several_windows_are_gone_through_one_by_one(self):
        self.bar.app_windows.return_value = [1, 2, 3]
        self.assertIn('"w2", "w3"', self.bar.press(app('A', 'a')))
        self.bar.in_front.return_value = True
        self.bar.press(app('A', 'a'))
        self.assertEqual([c.args[0] for c in self.bar.raise_window.call_args_list], [1, 3])

    def test_an_app_that_is_not_running_is_started(self):
        self.bar.app_windows.side_effect = [[], [], [9]]
        self.assertIn('started "A"', self.bar.press(app('A', 'a')))
        self.bar._start.assert_called_once()

    def test_failure_is_reported(self):
        self.bar.raise_window.return_value = False
        with self.assertRaisesRegex(ValueError, 'did not come to the front'):
            self.bar.press(app('A', 'a'))

    def test_starting_uses_the_pin_or_the_entry_of_the_button(self):
        bar, apps = Taskbar(Mock()), Mock()
        bar._start(STORE, 'Microsoft Store', apps)
        apps.launch.assert_called_once()
        apps.resolve.return_value = None
        with patch('os.startfile') as start:
            bar._start(STORE, 'Microsoft Store', apps)
        start.assert_called_once_with('shell:AppsFolder\\' + STORE)


class PanelTests(unittest.TestCase):
    def leave(self, kind, exe, shown=True, closes_after=1):
        """Presses of Escape, whether each was marked as this program's own, and the answer."""
        from skydive_agent.actions.windows_executor import recent_synthetic_esc
        marked = []
        bg = Mock(**{'_root.return_value': 7})
        bg._class_name.side_effect = lambda _: kind if len(marked) < closes_after else 'Notepad'
        bar = Taskbar(bg)
        bar._process, bar._shown = Mock(return_value=('', exe)), Mock(return_value=shown)
        with patch('taskbar.Activity.press_own_key', side_effect=lambda *_: marked.append(recent_synthetic_esc())), \
                patch('taskbar.time.sleep'):
            return marked, bar.leave_panel()

    def test_escape_goes_to_a_system_panel_only(self):
        self.assertEqual(self.leave('Chrome_WidgetWin_1', r'C:\a\explorer.exe'), ([], True))
        self.assertEqual(self.leave('Windows.UI.Core.CoreWindow', r'C:\a\game.exe'), ([], True))
        self.assertEqual(self.leave('ControlCenterWindow', r'C:\a\ShellHost.exe', shown=False), ([], True))
        # Marked, so that it is not taken for the user's Esc.
        self.assertEqual(self.leave('Windows.UI.Core.CoreWindow', r'C:\a\SearchHost.exe'), ([True], True))

    def test_a_panel_that_stays_open_is_reported(self):
        self.assertEqual(self.leave('Windows.UI.Core.CoreWindow', r'C:\a\SearchHost.exe', closes_after=2),
                         ([True] * 2, True))
        self.assertEqual(self.leave('Windows.UI.Core.CoreWindow', r'C:\a\SearchHost.exe', closes_after=99),
                         ([True] * 4, False))


class OwnKeyTests(unittest.TestCase):
    def test_a_key_of_this_program_is_not_the_user(self):
        from guard import Activity
        seen = iter([(1, 5, 5), (2, 5, 5), (3, 5, 5)])
        activity = Activity(probe=lambda: next(seen), own_foreground=lambda: False, same_window=lambda: True,
                            clock=lambda: 1.0)
        with patch.object(Activity, 'own_stamp', 2):
            self.assertFalse(activity.poll())
            self.assertFalse(activity.poll())  # its own key
            self.assertFalse(activity.disturbed())
            self.assertTrue(activity.poll())  # the next one is the user's


class ClickTests(TargetRuntimeTests):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.screen.items, self.screen.taskbar = [app('微信 - 1 个运行窗口 已固定', WECHAT), app('Gemini 已固定', 'g', 300)], True

    async def turn(self, *replies):
        self.replies = [*replies, 'done "好"\n']
        await asyncio.wait_for(self.session.perform(self.engine, '点任务栏', source='text'), 10)
        self.assertEqual(self.deliver.call_count, 0)  # no mouse message: the taskbar ignores it
        return str(self.asked[1])

    async def test_a_click_is_carried_out_and_reported(self):
        told = await self.turn('click 100 100 "微信"\nclick 300 100 "Gemini"\n')
        self.assertEqual(self.screen.pressed, ['微信'])  # the second one waits for a new look
        self.assertIn('to the front', told)

    async def test_other_clicks_are_refused_and_not_reported_as_done(self):
        self.assertIn('only a plain click works on the taskbar', await self.turn('right_click 100 100 "微信"\n'))
        self.assertEqual(self.screen.pressed, [])

    async def test_a_button_that_does_not_work_is_not_reported_as_done(self):
        self.screen.press_taskbar = Mock(side_effect=ValueError('no window'))
        self.assertIn('The taskbar button did not work', await self.turn('click 100 100 "微信"\n'))


for inherited in [n for n in dir(TargetRuntimeTests) if n.startswith('test_')]:
    setattr(ClickTests, inherited, None)  # they run in test_session.py
del TargetRuntimeTests

if __name__ == '__main__':
    unittest.main()
