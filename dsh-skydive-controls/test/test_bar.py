import own_home  # noqa: F401  (first: keeps the tests out of the real memory)
import io
import sys
import unittest
from unittest.mock import patch
from queue import SimpleQueue
from bar import BarState, read_commands


class BarTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.starts = []
        self.stops = []
        self.reports = []

        def new_session(report):
            self.reports.append(report)
            class Session:
                start = lambda _: self.starts.append('start')
                stop = lambda _: self.stops.append('stop')
            return Session()

        self.clock = self.enterContext(patch('bar.time.monotonic', return_value=10.0))
        self.bar = BarState(new_session, lambda s, e: self.events.append((s, e)))

    def test_new_window_is_muted_without_importing_voice(self):
        self.assertEqual(self.bar.state, 'paused')
        self.assertFalse(self.starts)
        self.assertFalse(self.reports)
        # Other test modules may have imported voice during discovery. Import the bar
        # independently so this also tests the package-qualified unittest invocation.
        import runpy
        from pathlib import Path
        with patch.dict(sys.modules):
            sys.modules.pop('voice', None)
            runpy.run_path(str(Path(__file__).resolve().parents[1] / 'bar.py'))
            self.assertFalse('voice' in sys.modules)

    def test_local_pause_revokes_old_reports_and_prevents_restart_while_stopping(self):
        self.bar.command('listen')
        self.bar.command('listen')
        self.assertEqual(self.bar.state, 'starting')
        self.assertEqual(len(self.starts), 1)
        old = self.reports[0]
        old('listening', None)
        self.bar.command('pause')
        self.bar.command('listen')
        old('working', None)
        self.assertEqual(self.bar.state, 'stopping')
        old('paused', None)
        self.clock.return_value += 1
        self.bar.command('listen')
        old('listening', None)
        self.assertEqual(self.bar.state, 'starting')
        self.assertEqual(len(self.starts), 2)
        self.assertEqual(len(self.stops), 1)

    def test_fast_second_activation_after_pause_never_reopens_mic(self):
        self.bar.command('listen')
        self.reports[0]('listening')
        self.bar.command('pause')
        self.reports[0]('paused')
        self.clock.return_value += .2
        self.events.clear()
        self.bar.command('listen')
        self.assertEqual(len(self.starts), 1)
        self.assertEqual(self.events, [('paused', None)], 'Host needs a reply even for a rejected restart')
        self.clock.return_value += .7
        self.bar.command('listen')
        self.assertEqual(len(self.starts), 2)

    def test_close_cancels_start_and_never_reopens(self):
        self.bar.command('listen')
        self.bar.command('close')
        self.bar.command('close')
        self.reports[0]('paused', None)
        self.bar.command('listen')
        self.assertEqual(self.bar.state, 'closed')
        self.assertEqual(len(self.stops), 1)
        self.assertEqual(len(self.starts), 1)

    def test_worker_stop_arms_timeout_before_cleanup(self):
        self.bar.command('listen')
        report = self.reports[0]
        report('listening')
        report('stopping')
        report('working')  # stale callback cannot clear the watchdog
        self.assertEqual(self.events[-1], ('stopping', None))
        self.bar.command('close')
        report('paused')
        self.assertEqual(self.bar.state, 'closed')

    def test_eof_closes_but_unrecognized_input_cannot_start_voice(self):
        q = SimpleQueue()
        read_commands(io.BytesIO(b'anything\nlisten now\npause\n'), q)
        while not q.empty():
            self.bar.command(q.get_nowait())
        self.assertEqual(self.bar.state, 'closed')
        self.assertFalse(self.starts)

    def test_only_direct_button_can_begin_selection_while_listening(self):
        self.bar.command('listen')
        selections = []
        self.bar.session.select_once = lambda: selections.append('manual')
        self.bar.manual_select()
        self.reports[0]('listening')
        self.bar.command('takeover')
        self.assertFalse(selections)
        self.bar.manual_select()
        self.reports[0]('working')
        self.bar.manual_select()
        self.assertEqual(selections,['manual'])

    def test_receipt_pipe_only_passes_known_codes_never_takeover_or_text(self):
        q = SimpleQueue()
        message_id = 'a' * 32
        read_commands(io.BytesIO((f'ack {message_id} requested\nack bad draft\n'
                                  f'ack {message_id} free text\ntakeover\n').encode()),q)
        self.bar.command('listen'); self.reports[0]('listening')
        receipts = []
        self.bar.session.ack = lambda *args: receipts.append(args)
        while not q.empty(): self.bar.command(q.get_nowait())
        self.assertEqual(receipts,[(message_id,'requested')])

    def test_handoff_separate_from_public_notice_and_not_replayed(self):
        self.bar.command('listen'); report = self.reports[0]
        report('listening'); request = {'id':'a'*32,'text':'hello','mode':'draft'}
        report('working',None,None,request)
        self.assertIsNone(self.bar.notice)
        self.assertEqual(self.bar.handoff,request)
        report('listening')
        self.assertIsNone(self.bar.handoff)
