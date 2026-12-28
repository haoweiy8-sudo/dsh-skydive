import own_home  # noqa: F401  (first: keeps the tests out of the real memory)
import asyncio
import io
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from PIL import Image
from skydive_agent.config import AppConfig
from skydive_agent.types import ActionCommand, ScreenFrame
from screens import FakeScreen
from targets import Control
import voice
from settings import Settings
from cursor_overlay import (
    CursorModel, NullCursor, RING_BRIGHT, RING_DIM, TRAIL_BRIGHT, TRAIL_DIM, _mix,
)


def setUpModule():
    # Whoever is using this computer must not influence the tests, and neither may their saved settings.
    patcher = patch.object(voice, 'load_settings', lambda: Settings(yieldToUser=False, confirm=False))
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)


class CursorModelTests(unittest.TestCase):
    def setUp(self):
        self.model = CursorModel()

    def test_hidden_until_a_listening_task_and_cleared_after_end(self):
        frame = self.model.sample(1)
        self.assertFalse(frame.visible)
        self.model.begin(2)
        self.assertFalse(self.model.sample(2).visible)
        self.model.hit(120, 80, 2.2)
        frame = self.model.sample(2.2)
        self.assertTrue(frame.visible)
        self.assertEqual((frame.x, frame.y), (120.0, 80.0))
        self.model.end(2.3)
        self.assertFalse(self.model.sample(2.3).visible)
        self.model.begin(3)
        frame = self.model.sample(3)
        self.assertEqual(self.model.hit(900, 700, 3), 3)  # a new task appears in place
        frame = self.model.sample(3)
        self.assertEqual((frame.x, frame.y), (900.0, 700.0))
        self.assertEqual(len(frame.pulses), 1)
        self.assertEqual(frame.pulses[0].progress, 0)

    def test_glide_is_continuous_and_a_retarget_starts_from_the_inflight_position(self):
        self.model.begin(0)
        self.assertEqual(self.model.move_to(100, 100, 0), 0)
        # 447px diagonal -> capped at 160ms, cubic ease-out.
        arrival = self.model.move_to(500, 300, 1.0)
        self.assertAlmostEqual(arrival, 1.16)
        self.assertEqual(self.model.position(1.0), (100.0, 100.0))
        halfway = self.model.sample(1.08)
        self.assertAlmostEqual(halfway.x, 450.0)
        self.assertAlmostEqual(halfway.y, 275.0)
        self.assertEqual(halfway.trail, ())
        end = self.model.sample(1.16)
        self.assertEqual((end.x, end.y), (500.0, 300.0))
        self.assertEqual((self.model.sample(1.5).x, self.model.sample(1.5).y), (500.0, 300.0))
        # The new target arrives halfway through the first glide.
        retarget = self.model.move_to(0, 300, 1.08)
        self.assertAlmostEqual(retarget, 1.24)
        start = self.model.sample(1.08)
        self.assertAlmostEqual(start.x, 450.0)
        self.assertAlmostEqual(start.y, 275.0)
        mid = self.model.sample(1.16)
        self.assertAlmostEqual(mid.x, 56.25)
        self.assertAlmostEqual(mid.y, 296.875)
        self.assertEqual((self.model.sample(1.24).x, self.model.sample(1.24).y), (0.0, 300.0))

    def test_click_ripple_waits_for_arrival_expands_then_expires(self):
        self.model.begin(0)
        self.model.move_to(0, 0, 0)
        arrival = self.model.hit(400, 300, 1.0)
        self.assertAlmostEqual(arrival, 1.16)
        self.assertEqual(self.model.sample(1.0).pulses, ())
        self.assertEqual(self.model.sample(1.15).pulses, ())
        born = self.model.sample(arrival).pulses[0]
        self.assertAlmostEqual(born.radius, 7.0)
        self.assertEqual(born.progress, 0.0)
        grown = self.model.sample(arrival + 0.19).pulses[0]
        self.assertAlmostEqual(grown.progress, 0.5)
        self.assertAlmostEqual(grown.radius, 25.0)
        self.assertAlmostEqual(grown.width, 2.1)
        self.assertEqual(grown.color, _mix(RING_BRIGHT, RING_DIM, grown.progress))
        self.assertNotEqual(grown.color, RING_BRIGHT)
        self.assertNotEqual(grown.color, RING_DIM)
        later = self.model.sample(arrival + 0.30).pulses[0]
        self.assertEqual(later.color, _mix(RING_BRIGHT, RING_DIM, later.progress))
        expired = self.model.sample(arrival + 0.38)
        self.assertEqual(expired.pulses, ())
        self.assertTrue(expired.visible)

    def test_double_right_click_and_scroll_pulses_have_distinct_feedback(self):
        self.model.begin(0)
        self.model.hit(10, 10, 0, 'double_click')
        self.assertEqual(len(self.model.sample(0).pulses), 1)
        self.assertEqual(len(self.model.sample(0.105).pulses), 2)
        self.assertTrue(all(p.kind == 'click' and p.x == 10 and p.y == 10
                            for p in self.model.sample(0.105).pulses))
        self.assertEqual(len(self.model.sample(0.42).pulses), 1)
        self.assertEqual(len(self.model.sample(0.505).pulses), 0)
        for kind, duration in (('right_click', 0.42), ('scroll_up', 0.46), ('scroll_down', 0.46),
                               ('scroll_left', 0.46), ('scroll_right', 0.46)):
            with self.subTest(kind=kind):
                self.model.begin(5)
                self.model.hit(20, 30, 5, kind)
                pulse = self.model.sample(5).pulses[0]
                self.assertEqual(pulse.kind, kind)
                self.assertEqual((pulse.x, pulse.y), (20.0, 30.0))
                self.assertEqual(len(self.model.sample(5 + duration - 0.001).pulses), 1)
                self.assertEqual(self.model.sample(5 + duration).pulses, ())

    def test_drag_path_uses_action_sample_timing_and_fades_its_trail_afterwards(self):
        self.model.begin(1)
        points = [(10, 10), (110, 10), (110, 60)]
        ending = self.model.follow(points, 2.0, lead=0.02, interval=0.01)
        self.assertAlmostEqual(ending, 2.04)
        first = self.model.sample(2.0)
        self.assertEqual((first.x, first.y), (10.0, 10.0))
        self.assertEqual(first.trail, ())
        corner = self.model.sample(2.03)
        self.assertEqual((corner.x, corner.y), (110.0, 10.0))
        self.assertEqual(corner.trail, ((10.0, 10.0), (110.0, 10.0)))
        self.assertEqual(corner.trail_width, 4.2)
        between = self.model.sample(2.035)
        self.assertAlmostEqual(between.x, 110.0)
        self.assertAlmostEqual(between.y, 35.0)
        self.assertEqual(len(between.trail), 3)
        end = self.model.sample(2.04)
        self.assertEqual((end.x, end.y), (110.0, 60.0))
        self.assertEqual(len(end.trail), 3)
        fading = self.model.sample(2.15)
        self.assertEqual(len(fading.trail), 3)
        self.assertAlmostEqual(fading.trail_width, 3.0)
        self.assertNotEqual(fading.trail_color, TRAIL_BRIGHT)
        self.assertNotEqual(fading.trail_color, TRAIL_DIM)
        finished = self.model.sample(2.27)
        self.assertTrue(finished.visible)
        self.assertEqual((finished.x, finished.y), (110.0, 60.0))
        self.assertEqual(finished.trail, ())
        self.assertEqual(finished.trail_width, 0.0)
        self.assertEqual(TRAIL_BRIGHT, '#5ab8ff')

    def test_color_mix_endpoints_are_stable(self):
        self.assertEqual(_mix(RING_BRIGHT, RING_DIM, 0), RING_BRIGHT)
        self.assertEqual(_mix(RING_BRIGHT, RING_DIM, 1), RING_DIM)
        self.assertEqual(NullCursor().suspend(), True)
        for method, args in (('begin', ()), ('end', ()), ('move_to', (1, 2)), ('hit', (1, 2)),
                             ('follow', ([(0, 0), (1, 1)],))):
            self.assertIsNone(getattr(NullCursor(), method)(*args))


class RecordingCursor(NullCursor):
    def __init__(self):
        self.calls = []
        self.suspended = False
        self.allow_suspend = True

    def begin(self):
        self.calls.append(('begin',))

    def end(self):
        self.calls.append(('end',))

    def move_to(self, x, y):
        self.calls.append(('move', float(x), float(y)))

    def hit(self, x, y, kind='click'):
        self.calls.append(('hit', float(x), float(y), kind))

    def follow(self, points, *, lead=0.015, interval=0.01):
        self.calls.append(('follow', list(points), lead, interval))

    def suspend(self, timeout=1.5):
        self.suspended = self.allow_suspend
        self.calls.append(('suspend', self.allow_suspend))
        return self.allow_suspend

    def resume(self):
        self.suspended = False
        self.calls.append(('resume',))


class CursorSessionTests(unittest.IsolatedAsyncioTestCase):
    async def test_pointer_is_visible_only_inside_an_authorized_perform(self):
        cursor = RecordingCursor()
        states = []
        seen = []
        session = voice.VoiceSession(lambda state, error=None: states.append((state, error)), cursor=cursor)

        async def submit(*args, **kwargs):
            seen.append((list(cursor.calls), list(states), session.working.is_set()))
            return {'status': 'completed'}

        engine = SimpleNamespace(submit_text=AsyncMock(side_effect=submit), executor=SimpleNamespace())
        self.assertEqual(cursor.calls, [])
        with patch.object(voice, 'desktop_available', return_value=True):
            result = await session.perform(engine, '测试指令')
        self.assertEqual(result, {'status': 'completed'})
        self.assertEqual(seen, [([('begin',)], [('working', None)], True)])
        self.assertEqual(cursor.calls, [('begin',), ('end',)])
        self.assertFalse(session.working.is_set())
        self.assertIsNone(voice.CURRENT.get())

    async def test_pointer_is_cleared_when_the_model_raises(self):
        cursor = RecordingCursor()
        session = voice.VoiceSession(lambda *_: None, cursor=cursor)
        engine = SimpleNamespace(submit_text=AsyncMock(side_effect=RuntimeError('engine failed')),
                                 executor=SimpleNamespace())
        with patch.object(voice, 'desktop_available', return_value=True):
            with self.assertRaisesRegex(RuntimeError, 'engine failed'):
                await session.perform(engine, '测试指令')
        self.assertEqual(cursor.calls, [('begin',), ('end',)])
        self.assertFalse(session.working.is_set())
        self.assertIsNone(voice.CURRENT.get())

    async def test_stop_hides_the_pointer_immediately_even_while_work_is_pending(self):
        cursor = RecordingCursor()
        session = voice.VoiceSession(lambda *_: None, cursor=cursor)
        entered, release = asyncio.Event(), asyncio.Event()

        async def wait_for_model(*args, **kwargs):
            entered.set()
            await release.wait()
            return {'status': 'completed'}

        engine = SimpleNamespace(submit_text=AsyncMock(side_effect=wait_for_model), executor=SimpleNamespace())
        with patch.object(voice, 'desktop_available', return_value=True):
            task = asyncio.create_task(session.perform(engine, '测试指令'))
            await asyncio.wait_for(entered.wait(), 1)
            self.assertEqual(cursor.calls, [('begin',)])
            session.stop()
            self.assertEqual(cursor.calls[-1], ('end',))
            release.set()
            self.assertEqual(await task, {'status': 'completed'})
        self.assertEqual(cursor.calls.count(('begin',)), 1)
        self.assertEqual(cursor.calls.count(('end',)), 2)
        self.assertFalse(session.working.is_set())

    async def test_real_background_executor_traces_pointer_actions_without_foreground_input(self):
        from skydive_agent.actions import background_input as bg
        from skydive_agent.actions.windows_executor import WindowsExecutor

        cursor = RecordingCursor()
        session = voice.VoiceSession(lambda *_: None, cursor=cursor)
        actions = voice.background_executor('pixel')
        actions.screen, session.names = FakeScreen(root=1), True
        session.working.set()
        token = voice.CURRENT.set(session)
        self.addCleanup(voice.CURRENT.reset, token)
        expected = [
            ('move', {'x': 11, 'y': 22}, ('move', 11.0, 22.0)),
            ('click', {'x': 30, 'y': 40}, ('hit', 30.0, 40.0, 'click')),
            ('click', {'x': 31, 'y': 41, 'button': 'right'}, ('hit', 31.0, 41.0, 'right_click')),
            ('right_click', {'x': 32, 'y': 42}, ('hit', 32.0, 42.0, 'right_click')),
            ('double_click', {'x': 33, 'y': 43}, ('hit', 33.0, 43.0, 'double_click')),
            ('scroll', {'x': 50, 'y': 60, 'dy': -4}, ('hit', 50.0, 60.0, 'scroll_up')),
            ('scroll', {'x': 50, 'y': 60, 'dy': 4}, ('hit', 50.0, 60.0, 'scroll_down')),
            ('scroll', {'x': 50, 'y': 60, 'dx': 3}, ('hit', 50.0, 60.0, 'scroll_right')),
            ('scroll', {'x': 50, 'y': 60, 'dx': -3}, ('hit', 50.0, 60.0, 'scroll_left')),
        ]
        with patch.object(voice, 'desktop_available', return_value=True), \
             patch.object(bg, 'background_enabled', return_value=True), \
             patch.object(bg, 'execute', return_value=True) as deliver, \
             patch.object(WindowsExecutor, '_send_inputs') as foreground:
            for verb, args, expected_call in expected:
                cursor.calls.clear()
                result = await actions.execute(ActionCommand(verb, args,
                                                             f'{verb} {args.get("x")} {args.get("y")} "确定"'), None)
                self.assertTrue(result.ok, result.error)
                self.assertEqual(cursor.calls, [expected_call])

            cursor.calls.clear()
            result = await actions.execute(ActionCommand('drag', {'x1': 10, 'y1': 20, 'x2': 150, 'y2': 70},
                                                          'drag 10 20 150 70 "确定" to "确定"'), None)
            self.assertTrue(result.ok, result.error)
            self.assertTrue(session.halted)  # nothing else happens before a new screenshot
            tag, points, lead, interval = cursor.calls[0]
            self.assertEqual(tag, 'follow')
            self.assertEqual(len(points), 15)
            self.assertAlmostEqual(points[0][0], 10.0)
            self.assertAlmostEqual(points[0][1], 20.0)
            self.assertAlmostEqual(points[-1][0], 150.0)
            self.assertAlmostEqual(points[-1][1], 70.0)
            self.assertEqual((lead, interval), (0.015, 0.01))

            cursor.calls.clear()
            session.halted = False
            session.allowed.add(('drag', 1))  # the user agreed to drawing in this window
            actions.screen.everywhere, actions.screen.items = '', [Control('远处', '', 50000, 900, 900)]
            result = await actions.execute(ActionCommand('circle', {'cx': 100, 'cy': 100, 'r': 20, 'segments': 16},
                                                         'circle'), None)
            self.assertTrue(result.ok)
            tag, points, lead, interval = cursor.calls[0]
            self.assertEqual(tag, 'follow')
            self.assertEqual(len(points), 17)
            self.assertAlmostEqual(points[0][0], 120.0, places=3)
            self.assertAlmostEqual(points[0][1], 100.0, places=3)
            self.assertEqual((lead, interval), (0.015, 0.006))

            cursor.calls.clear()
            for verb, args in (('type', {'text': 'hello'}), ('press', {'keys': ['CTRL', 'A']})):
                result = await actions.execute(ActionCommand(verb, args, verb), None)
                self.assertTrue(result.ok)
            self.assertEqual(cursor.calls, [])
            self.assertEqual(deliver.call_count, len(expected) + 4)
            foreground.assert_not_called()

    async def test_failed_background_action_clears_the_pointer(self):
        from skydive_agent.actions import background_input as bg

        cursor = RecordingCursor()
        session = voice.VoiceSession(lambda *_: None, cursor=cursor)
        actions = voice.background_executor('pixel')
        actions.screen, session.names = FakeScreen(root=1), True
        session.working.set()
        token = voice.CURRENT.set(session)
        self.addCleanup(voice.CURRENT.reset, token)
        with patch.object(voice, 'desktop_available', return_value=True), \
             patch.object(bg, 'background_enabled', return_value=True), \
             patch.object(bg, 'execute', side_effect=RuntimeError('no target')):
            result = await actions.execute(ActionCommand('click', {'x': 2, 'y': 3}, 'click 2 3 "确定"'), None)
        self.assertFalse(result.ok)
        self.assertEqual(cursor.calls[0], ('hit', 2.0, 3.0, 'click'))
        self.assertEqual(cursor.calls[-1], ('end',))


class CursorCaptureTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.cfg = voice.configure(AppConfig())
        self.cfg.vad.backend = 'energy'
        self.cfg.llm.fallback_base_url = 'https://example.invalid'
        memory = io.BytesIO()
        Image.new('RGB', (48, 32), 'white').save(memory, 'JPEG')
        self.frame = ScreenFrame(memory.getvalue(), 48, 32, seq=1)

    def model(self):
        class Model:
            last_usage = {}
            last_ttft_ms = None

            async def detect_max_model_len(self):
                return None

            async def stream_fast_action(self, messages):
                yield 'say "测试"\ndone\n'
        return Model()

    async def test_real_runtime_hides_pointer_for_each_capture_then_shows_it_again(self):
        cursor = RecordingCursor()
        session = voice.VoiceSession(lambda *_: None, cursor=cursor)
        capture_calls = []

        def snapshot(config, seq):
            self.assertTrue(cursor.suspended, 'capture ran while the pointer was visible')
            cursor.calls.append(('capture',))
            capture_calls.append(seq)
            return self.frame

        with patch.object(voice, 'desktop_available', return_value=True), \
             patch.object(voice, 'capture', side_effect=snapshot), \
             patch('pathlib.Path.write_bytes', side_effect=AssertionError('unexpected screenshot file')):
            engine = voice.make_engine(self.cfg, Mock(), llm=self.model())
            result = await session.perform(engine, '请回答测试')
            await engine.aclose()
        self.assertEqual(result['status'], 'completed')
        names = [call[0] for call in cursor.calls]
        self.assertTrue(capture_calls)
        self.assertEqual(names[0], 'begin')
        self.assertEqual(names[-1], 'end')
        self.assertEqual(names.count('capture'), len(capture_calls))
        self.assertEqual(names.count('suspend'), len(capture_calls))
        self.assertEqual(names.count('resume'), len(capture_calls))
        self.assertFalse(cursor.suspended)
        for index in range(len(names)):
            if names[index] == 'capture':
                self.assertEqual(names[index - 1], 'suspend')
                self.assertEqual(names[index + 1], 'resume')

    async def test_capture_is_never_taken_if_overlay_cannot_be_hidden(self):
        cursor = RecordingCursor()
        cursor.allow_suspend = False
        session = voice.VoiceSession(lambda *_: None, cursor=cursor)
        with patch.object(voice, 'desktop_available', return_value=True), \
             patch.object(voice, 'capture', side_effect=AssertionError('unsafe capture')) as capture:
            engine = voice.make_engine(self.cfg, Mock(), llm=self.model())
            try:
                result = await session.perform(engine, '请回答测试')
            except Exception:
                result = {'status': 'error'}
            await engine.aclose()
        capture.assert_not_called()
        self.assertNotEqual(result.get('status'), 'completed')
        names = [call[0] for call in cursor.calls]
        self.assertEqual(names[0], 'begin')
        self.assertIn('suspend', names)
        self.assertIn('resume', names)
        self.assertEqual(names[-1], 'end')
        self.assertFalse(cursor.suspended)
