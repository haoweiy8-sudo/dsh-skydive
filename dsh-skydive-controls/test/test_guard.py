import own_home  # noqa: F401  (first: keeps the tests out of the real memory)
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest

from guard import Activity, caption_risk, key_risk, risk_of, spoken_answer


def cmd(verb, **args):
    return SimpleNamespace(verb=verb, args=args)


class RiskTests(unittest.TestCase):
    def test_captions(self):
        risky = {'send': ['发送', '发送(S)', '立即发布', '提交', 'Send', 'Send message', 'Submit order form', 'Post', 'Reply'],
                 'delete': ['删除', '永久删除', '清空回收站', 'Delete', 'Uninstall', 'Empty Recycle Bin', '移除'],
                 'pay': ['立即支付', '去付款', '确认下单', 'Buy now', 'Checkout', 'Place your order'],
                 'system': ['关机', '重启', 'Shut down', 'Sign out'],
                 'grant': ['同意', '授权', 'Authorize']}
        for reason, names in risky.items():
            for name in names:
                with self.subTest(name=name):
                    self.assertEqual(caption_risk(name), reason)
        for name in ['', None, '搜索', '打开', '取消', '取消发送', '不删除', '撤销删除', '发送记录', '发送设置', 'Cancel',
                     'Posts', 'Sender', 'Undo delete', '保存', '7', '=', 'x' * 41 + '删除',
                     '这封邮件说明如何发送申请材料以及相关时间安排，请在月底以前阅读完全部的内容并保存一份副本备用']:
            with self.subTest(name=name):
                self.assertIsNone(caption_risk(name))

    def test_keys_depend_on_the_receiving_window(self):
        self.assertEqual(key_risk(['enter'], '微信'), 'send')
        self.assertEqual(key_risk(['Return'], '张三 - Microsoft Teams'), 'send')
        self.assertIsNone(key_risk(['enter'], '无标题 - 记事本'))
        self.assertIsNone(key_risk(['enter'], '百度一下，你就知道 - Edge'))
        self.assertEqual(key_risk(['ctrl', 'enter'], '无标题'), 'send')
        self.assertEqual(key_risk(['delete'], '下载', 'CabinetWClass'), 'delete')
        self.assertIsNone(key_risk(['delete'], '无标题 - 记事本', 'Notepad'))
        self.assertEqual(key_risk(['shift', 'del']), 'delete')
        self.assertEqual(key_risk(['alt', 's'], '收件箱 - Outlook'), 'send')
        self.assertIsNone(key_risk(['ctrl', 's'], '收件箱 - Outlook'))

    def test_actions_use_the_real_control_and_window(self):
        point = lambda x, y: (x * 2, y * 2)
        seen = []
        caption = lambda x, y: seen.append((x, y)) or '发送'
        window = lambda: ('微信', 'WeChatMainWnd')
        self.assertEqual(risk_of(cmd('click', x=5, y=6), point, caption=caption), ('send', '发送'))
        self.assertEqual(seen, [(10, 12)])
        self.assertEqual(risk_of(cmd('press', keys=['enter']), point, window=window)[0], 'send')
        self.assertEqual(risk_of(cmd('type', text='你好\n'), point, window=window)[0], 'send')
        self.assertIsNone(risk_of(cmd('type', text='你好'), point, window=lambda: self.fail('not needed')))
        self.assertIsNone(risk_of(cmd('press', keys=['tab']), point, window=lambda: self.fail('not needed')))
        self.assertIsNone(risk_of(cmd('scroll', x=1, y=1, dx=0, dy=9), point))
        self.assertIsNone(risk_of(cmd('click', x=1, y=1), point, caption=lambda *_: '搜索'))

    def test_only_plain_answers_count(self):
        for yes in ('好', '好的。', '可以', '确认', '发吧', 'Yes.', 'OK', 'go ahead', '是的'):
            self.assertIs(spoken_answer(yes), True, yes)
        for no in ('不', '不要', '取消', '算了吧', '停下', 'No', "don't", '别发'):
            self.assertIs(spoken_answer(no), False, no)
        for other in ('好像不对', '可以改成周五吗', '不要发给他改发给李四', '', '确认一下价格'):
            self.assertIsNone(spoken_answer(other), other)


class ActivityTests(unittest.TestCase):
    def setUp(self):
        self.now, self.input, self.own, self.same = 0.0, (1, 0, 0), False, True
        self.activity = Activity(probe=lambda: self.input, own_foreground=lambda: self.own,
                                 same_window=lambda: self.same, clock=lambda: self.now)

    def at(self, now, value):
        self.now, self.input = now, value
        return self.activity.poll()

    def test_mouse_movement_pauses_until_idle_without_marking_the_screen_changed(self):
        self.assertFalse(self.at(0, (1, 0, 0)))
        self.assertTrue(self.at(0.1, (2, 50, 0)))
        self.assertTrue(self.at(0.9, (2, 50, 0)))
        self.assertFalse(self.activity.disturbed())
        self.assertFalse(self.at(1.1, (2, 50, 0)))

    def test_typing_in_another_app_pauses_and_marks_a_change_once(self):
        self.at(0, (1, 0, 0))
        self.assertTrue(self.at(0.1, (2, 0, 0)))
        self.assertTrue(self.activity.disturbed())
        self.assertFalse(self.activity.disturbed())

    def test_typing_in_an_unrelated_window_does_not_spoil_the_screenshot(self):
        self.same = False
        self.at(0, (1, 0, 0))
        self.assertTrue(self.at(0.1, (2, 0, 0)))
        self.assertFalse(self.activity.disturbed())

    def test_typing_to_skydive_is_not_taking_the_controls_back(self):
        self.own = True
        self.at(0, (1, 0, 0))
        self.assertFalse(self.at(0.1, (2, 0, 0)))
        self.assertTrue(self.at(0.2, (3, 90, 0)), 'moving the mouse still pauses')

    def test_no_new_input_means_background_actions_are_not_mistaken_for_the_user(self):
        for step in range(5):
            self.assertFalse(self.at(step, (7, step * 100, 0)))



class RealAccessibilityTests(unittest.TestCase):
    def test_names_stay_readable_after_audio_used_the_same_worker_thread(self):
        """Regression: PortAudio's COM mode made every later name lookup fail, so nothing was ever asked."""
        script = (
            "import sys, ctypes; sys.path.insert(0, sys.argv[1])\n"
            "from concurrent.futures import ThreadPoolExecutor\n"
            "import voice, guard\n"
            "pool = ThreadPoolExecutor(1)\n"
            "pool.submit(ctypes.windll.ole32.CoInitializeEx, None, 2).result()\n"  # what PortAudio does
            "print(pool.submit(guard.prepare_names).result(), pool.submit(guard.names_ready).result())\n")
        root = str(Path(__file__).resolve().parents[1])
        out = subprocess.run([sys.executable, '-B', '-c', script, root], capture_output=True, text=True, timeout=60)
        self.assertEqual(out.stdout.split(), ['True', 'True'], out.stderr[-800:])


if __name__ == '__main__':
    unittest.main()
