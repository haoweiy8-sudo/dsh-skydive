"""Typed input, microphone switching and the shortcut helper, without a window."""
import own_home  # noqa: F401  (first: keeps the tests out of the real memory)
import io
from queue import SimpleQueue
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from bar import BarState, read_commands
from hotkey import Shortcut
from settings_window import describe, model_id


class TextTests(unittest.TestCase):
    def setUp(self):
        self.calls, self.events = [], []
        self.enterContext(patch('bar.time.monotonic', return_value=10.0))

        def factory(report, **options):
            self.report = report
            self.accepts = True
            return SimpleNamespace(
                mic_on=not options, start=lambda: self.calls.append(('start', options)),
                stop=lambda: self.calls.append('stop'), stop_task=lambda: self.calls.append('stop_task'),
                set_mic=lambda on: self.calls.append(('mic', on)),
                submit=lambda text: self.accepts and not self.calls.append(('text', text)))
        self.bar = BarState(factory, lambda s, e: self.events.append(s))

    def test_typing_starts_a_session_without_a_microphone(self):
        self.assertFalse(self.bar.send('   '))
        self.assertTrue(self.bar.send(' 打开记事本 '))
        self.assertEqual(self.calls, [('start', {'first': '打开记事本'})])
        self.report('working')
        self.assertFalse(self.bar.mic_on)
        self.assertIsNone(self.bar.take_draft())
        self.assertTrue(self.bar.send('写一句话'))
        self.assertEqual(self.calls[-1], ('text', '写一句话'))

    def test_words_come_back_when_nothing_could_run(self):
        self.bar.send('打开记事本')
        self.report('stopping')
        self.assertFalse(self.bar.send('又一句'), 'text typed while stopping stays in the box')
        self.report('paused', 'route')
        self.assertEqual(self.bar.error, 'route')
        self.assertEqual(self.bar.take_draft(), '打开记事本')
        self.assertIsNone(self.bar.take_draft())

    def test_an_ending_session_refuses_text(self):
        self.bar.command('listen')
        self.report('listening')
        self.accepts = False
        self.assertFalse(self.bar.send('迟到'))

    def test_microphone_button_mutes_a_task_but_ends_idle_listening(self):
        self.bar.toggle_mic()
        self.assertEqual(self.calls, [('start', {})])
        self.report('listening')
        self.report('working')
        self.bar.toggle_mic()
        self.assertEqual(self.calls[-1], ('mic', False))
        self.bar.session.mic_on = False
        self.bar.toggle_mic()
        self.assertEqual(self.calls[-1], ('mic', True))
        self.bar.session.mic_on = True
        self.report('listening')
        self.bar.toggle_mic()
        self.assertEqual(self.calls[-1], 'stop')

    def test_stop_button_only_works_during_a_task(self):
        self.bar.stop_task()
        self.bar.command('listen')
        self.report('listening')
        self.bar.stop_task()
        self.assertNotIn('stop_task', self.calls)
        self.report('working')
        self.bar.stop_task()
        self.assertEqual(self.calls[-1], 'stop_task')

    def test_host_may_ask_for_focus_but_never_send_text(self):
        queue = SimpleQueue()
        read_commands(io.BytesIO(b'focus\nfocus now\ntext hello\nallow\n'), queue)
        self.assertEqual([queue.get_nowait() for _ in range(queue.qsize())], ['focus', 'close'])


class ShortcutTests(unittest.TestCase):
    def test_follows_settings_and_reports_a_shortcut_in_use(self):
        wanted, free, log, events = ['ctrl+alt+space'], [True], [], []
        shortcut = Shortcut(lambda mods, key: log.append((mods, key)) or free[0], lambda: log.append('off'),
                            lambda: wanted[0], lambda **event: events.append(event))
        shortcut.refresh(), shortcut.refresh()
        self.assertEqual(log, [(3, 0x20)])
        wanted[0], free[0] = 'ctrl+f9', False
        shortcut.refresh()
        self.assertEqual(log[1:], ['off', (2, 0x78)])
        wanted[0] = ''
        shortcut.refresh()
        shortcut.close()
        self.assertEqual(log[3:], [], 'a shortcut that was never registered must not be released')
        self.assertEqual([e['event'] for e in events], ['ready', 'busy', 'off'])


class ModelListTests(unittest.TestCase):
    def test_the_stored_id_survives_the_friendly_text(self):
        for item in ({'id': 'deepseek-flash', 'label': 'DeepSeek V4.1 Flash'}, {'id': 'a/b', 'ready': False},
                     {'id': 'a/b', 'label': 'B', 'ready': False}, {'id': 'x', 'label': 'x'}):
            self.assertEqual(model_id(describe(item)), item['id'])
        self.assertEqual(model_id(' typed-by-hand '), 'typed-by-hand')
        self.assertIn('未配置密钥', describe({'id': 'x', 'ready': False}))


if __name__ == '__main__':
    unittest.main()
