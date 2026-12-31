"""Typed input, steering, approvals, live microphone switching and the real runtime with a fake model."""
import own_home  # noqa: F401  (first: keeps the tests out of the real memory)
import asyncio
import io
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import httpx
from PIL import Image
from skydive_agent.audio.vad import VADEvent
from skydive_agent.config import AppConfig
from skydive_agent.llm.client import LLMCallResult
from skydive_agent.types import ScreenFrame
import voice
from screens import FakeScreen, keypad
from settings import Memory, Settings
from targets import Control

QUICK = Settings(actionSpeed='fast', yieldToUser=False)


def big_picture(cfg, seq):
    memory = io.BytesIO()
    Image.new('RGB', (1000, 600), 'white').save(memory, 'JPEG')
    return ScreenFrame(memory.getvalue(), 1000, 600, seq=seq)


class Base(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.memory = Memory(Path(self.enterContext(tempfile.TemporaryDirectory())) / 'memory.json')
        self.enterContext(patch.object(voice, 'desktop_available', return_value=True))

    async def until(self, predicate, seconds=2):
        async with asyncio.timeout(seconds):
            while not predicate():
                await asyncio.sleep(.003)


class SessionBase(Base):
    """A session with a fake engine and microphone."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.states, self.notices = [], []
        self.stream = SimpleNamespace(samplerate=16000, active=True, closed=False)
        self.stream.close = lambda: setattr(self.stream, 'closed', True)
        self.stream.abort = lambda: None
        self.mic = self.enterContext(patch.object(voice, 'open_input', return_value=self.stream))
        self.enterContext(patch.object(voice, 'watch_escape', return_value=Mock()))
        self.enterContext(patch.object(httpx.AsyncClient, 'get', return_value=httpx.Response(
            200, request=httpx.Request('GET', 'http://127.0.0.1:8791/health'),
            json={'ok': True, 'model': 'deepseek-flash'})))
        self.goals, self.release = [], asyncio.Event()
        self.running = None

        async def submit(goal, *, source, wait):
            self.goals.append((goal, source))
            self.running = asyncio.ensure_future(self.release.wait())
            try:
                await self.running
            finally:
                self.running = None
            return {'status': 'completed'}

        async def stop(reason):
            if self.running:
                self.running.cancel()
        self.engine = SimpleNamespace(
            asr=SimpleNamespace(transcribe=AsyncMock()), vad=SimpleNamespace(feed=Mock(return_value=[]), reset=Mock()),
            submit_text=submit, stop_current=AsyncMock(side_effect=stop),
            executor=SimpleNamespace(execute=AsyncMock(return_value=SimpleNamespace(ok=True))),
            memory=SimpleNamespace(append_user=Mock(), append_assistant=Mock()))
        self.enterContext(patch.object(voice, 'prepare', new=AsyncMock(return_value=self.engine)))

    def open(self, **options):
        def record(state, error=None, notice=None, handoff=None):
            self.states.append(state)
            if notice:
                self.notices.append(notice)
        self.session = voice.VoiceSession(record, settings=QUICK, memory=self.memory, **options)
        self.session.adapter = SimpleNamespace(snapshot=lambda: None)
        self.worker = asyncio.create_task(self.session.run())
        self.addAsyncCleanup(self.finish)

    async def finish(self):
        self.session.stop()
        await asyncio.wait_for(asyncio.gather(self.worker, return_exceptions=True), 2)

    def say(self, text):
        self.engine.asr.transcribe.return_value = SimpleNamespace(text=text)
        self.engine.vad.feed.return_value = [VADEvent(k, b'\0' * 1024, 32) for k in ('speech_start', 'speech_end')]
        self.mic.call_args.args[0](b'\0' * 1280)


class SessionTests(SessionBase):
    async def test_typed_task_runs_without_the_microphone_and_then_ends(self):
        self.open(mic=False, first='把窗口整理一下')
        await self.until(lambda: self.goals)
        self.assertEqual(self.goals, [('把窗口整理一下', 'text')])
        self.assertFalse(self.session.mic_on)
        self.release.set()
        self.assertIsNone(await asyncio.wait_for(self.worker, 2))
        self.mic.assert_not_called()
        self.assertEqual(self.states, ['working', 'listening', 'stopping'])
        self.assertFalse(self.session.submit('太晚了'), 'an ended session must refuse text instead of losing it')
        self.assertGreater(self.engine.context_until, time.monotonic())
        self.assertIn('把窗口整理一下', self.memory.digest())

    async def test_typed_and_spoken_words_steer_the_running_task(self):
        self.open()
        await self.until(lambda: self.states == ['listening'])
        self.say('整理桌面文件')
        await self.until(lambda: len(self.goals) == 1)
        self.assertTrue(self.session.submit('只整理图片'))
        await self.until(lambda: len(self.goals) == 2)
        self.say('放到新建的文件夹')
        await self.until(lambda: len(self.goals) == 3)
        second, third = self.goals[1][0], self.goals[2][0]
        self.assertIn('整理桌面文件', second)
        self.assertIn('New instruction (takes priority): 只整理图片', second)
        self.assertIn('整理桌面文件；只整理图片', third)
        self.assertEqual([call.args[0] for call in self.engine.stop_current.await_args_list],
                         ['superseded_by_new_input'] * 2)
        self.assertNotIn('listening', self.states[1:], 'steering must not look like the task ended')
        self.release.set()
        await self.until(lambda: self.states[-1] == 'listening')
        self.assertFalse(self.notices)

    async def test_stop_ends_the_task_but_keeps_listening(self):
        for how in ('button', 'voice'):
            with self.subTest(how=how):
                self.goals.clear(), self.states.clear()
                self.open()
                await self.until(lambda: self.states == ['listening'])
                self.say('整理桌面文件')
                await self.until(lambda: self.goals)
                self.session.stop_task() if how == 'button' else self.say('停下。')
                await self.until(lambda: self.states[-1] == 'listening')
                self.assertTrue(self.session.mic_on)
                self.assertEqual(self.engine.stop_current.await_args.args, ('user_stop',))
                self.assertFalse(self.worker.done())
                self.assertFalse(self.notices)
                await self.finish()

    async def test_microphone_can_be_muted_and_opened_during_a_typed_task(self):
        self.open(mic=False, first='整理桌面文件')
        await self.until(lambda: self.goals)
        self.session.set_mic(True)
        await self.until(lambda: self.session.mic_on)
        self.say('只要图片')
        await self.until(lambda: len(self.goals) == 2)
        self.session.set_mic(False)
        await self.until(lambda: not self.session.mic_on)
        self.assertTrue(self.stream.closed)
        self.assertTrue(self.session.busy_task, 'muting must not end the task')
        self.say('不应该听到')
        await asyncio.sleep(.05)
        self.assertEqual(len(self.goals), 2)
        self.release.set()
        self.assertIsNone(await asyncio.wait_for(self.worker, 2))

    async def test_a_missing_microphone_does_not_break_a_typed_task(self):
        self.mic.side_effect = voice.Unavailable('mic')
        self.open(mic=False, first='整理桌面文件')
        await self.until(lambda: self.goals)
        self.session.set_mic(True)
        await self.until(lambda: self.session.feedback == 'mic_failed')
        self.assertTrue(self.session.busy_task)

    async def test_ordinary_send_requests_reach_the_planner_only_with_approvals_on(self):
        self.open()
        await self.until(lambda: self.states == ['listening'])
        self.say('把这张图发给张三')
        await self.until(lambda: self.goals)
        self.session.stop_task()
        await self.until(lambda: self.states[-1] == 'listening')
        self.session.settings = Settings(confirm=False)
        self.say('把这张图发给李四')
        await self.until(lambda: self.session.feedback == 'blocked')
        self.assertEqual(len(self.goals), 1)

    async def test_handoff_words_never_interrupt_a_running_task(self):
        self.open()
        await self.until(lambda: self.states == ['listening'])
        self.say('整理桌面文件')
        await self.until(lambda: self.goals)
        self.say('发给 DSH：你好')
        await self.until(lambda: self.session.feedback == 'blocked')
        self.assertTrue(self.session.busy_task)
        self.assertEqual(len(self.goals), 1)

    async def test_memory_and_clear_phrases_need_no_model(self):
        self.open()
        await self.until(lambda: self.states == ['listening'])
        self.session.notes = Mock()
        self.say('记住：报告在 D 盘')
        await self.until(lambda: self.session.feedback == 'remembered')
        self.assertIn('报告在 D 盘', self.memory.digest())
        self.say('清除标注')
        await self.until(lambda: self.session.feedback == 'cleared')
        self.session.notes.clear.assert_called_once()
        self.say('重置记忆')
        await self.until(lambda: self.session.feedback == 'forgotten')
        self.assertEqual(self.memory.digest(), '')
        self.assertFalse(self.goals)

    async def test_early_open_starts_before_the_sentence_ends_and_is_not_repeated(self):
        self.engine.vad.backend_name = 'silero'
        self.engine.cfg = SimpleNamespace(vad=SimpleNamespace(silero_threshold=.5))
        self.open()
        await self.until(lambda: self.states == ['listening'])
        speech = b'\1\0' * 16000  # one second
        texts = iter(['打开记事本然后写一', '打开记事本然后写一首诗'])
        self.engine.asr.transcribe.side_effect = lambda *_: SimpleNamespace(text=next(texts))

        async def hear(kind, pcm):
            self.engine.vad.feed.return_value = [VADEvent(kind, pcm, 32, speech_prob=.9)]
            self.mic.call_args.args[0](b'\0' * 1280)
            await asyncio.sleep(.02)
        await hear('speech_start', speech)
        await hear('speech_chunk', b'\1\0' * 512)
        await hear('speech_chunk', b'\1\0' * 512)
        self.engine.executor.execute.assert_awaited_once()
        self.assertEqual(self.engine.executor.execute.await_args.args[0].args, {'text': 'notepad'})
        self.assertFalse(self.goals, 'the rest must wait for the complete sentence')
        await hear('speech_end', speech)
        await self.until(lambda: self.goals)
        self.assertIn('打开记事本然后写一首诗', self.goals[0][0])
        self.assertIn('Already done while the user was still speaking: open_app "notepad"', self.goals[0][0])


class EarlyOpenTests(unittest.TestCase):
    def test_only_a_leading_open_request_followed_by_more_words(self):
        for phrase, target in {'打开计算器然后算一下': 'calculator', '请帮我打开记事本，再写一句': 'notepad',
                               'open edge and then search': 'edge'}.items():
            self.assertEqual(voice.early_open(phrase).args['text'], target)
        for phrase in ('打开计算器', '不要打开计算器然后', '删除文件然后打开计算器', '打开文件然后', '关闭记事本然后打开'):
            self.assertIsNone(voice.early_open(phrase), phrase)

    def test_escape_needs_two_presses_within_a_second_except_during_real_input(self):
        now, single, stops = [0.0], [False], []
        press = voice.escape_handler(lambda: stops.append(now[0]), lambda: single[0], lambda: now[0])
        for at in (0, 1.5, 3.0):
            now[0] = at
            press()
        self.assertFalse(stops)
        now[0] = 3.9
        press()
        self.assertEqual(stops, [3.9])
        single[0], now[0] = True, 20
        press()
        self.assertEqual(stops, [3.9, 20])


def picture(cfg, seq):
    data = io.BytesIO()
    Image.new('RGB', (48, 32), (seq * 40 % 255, 90, 90)).save(data, 'JPEG')
    return ScreenFrame(data.getvalue(), 48, 32, seq=seq)


DONE_REVIEW = '{"task_completed": true, "should_continue": false, "next_action_plan": ""}'


class RuntimeTests(Base):
    """The installed runtime end to end; the model, screen and input delivery are fakes."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.replies, self.asked, self.usage = [], [], {}
        test = self

        class Model:
            last_usage = {}
            last_ttft_ms = None
            async def detect_max_model_len(self): return None
            async def stream_fast_action(self, messages):
                test.asked.append(messages)
                self.last_usage = test.usage
                yield test.replies.pop(0)
        from skydive_agent.actions import background_input as bg
        self.deliver = self.enterContext(patch.object(bg, 'execute', return_value=True))
        self.enterContext(patch.object(voice, 'capture', side_effect=picture))
        self.risk = self.enterContext(patch.object(voice, 'risk_of', return_value=None))
        self.names = self.enterContext(patch.object(voice, 'names_ready', return_value=True))
        cfg = voice.configure(AppConfig())
        cfg.vad.backend = 'energy'
        self.engine = voice.make_engine(cfg, Mock(), llm=Model())
        self.addAsyncCleanup(self.engine.aclose)
        self.engine.executor.screen = FakeScreen()
        self.notes = Mock()
        self.notes.suspend.return_value = self.notes.show.return_value = self.notes.style.return_value = True
        self.session = voice.VoiceSession(lambda *_: None, settings=QUICK, memory=self.memory, notes=self.notes)

    async def test_replies_and_annotations_are_shown_instead_of_dropped(self):
        self.replies = ['ellipse 20 10 8 4 0 color=coral width=5\nlabel 10 10 "点这里"\n'
                        '{"verb":"style","text":"white","bg":"navy"}\nsay "设置在左下角"\ndone "已指出"\n']
        result = await self.session.perform(self.engine, '设置在哪里', source='text')
        self.assertEqual(result['status'], 'completed', result)
        self.assertEqual([c.args[0].verb for c in self.notes.show.call_args_list], ['pen', 'label'])
        self.notes.style.assert_called_once_with('white', 'navy')
        self.notes.say.assert_called_once_with('设置在左下角')
        self.deliver.assert_not_called()

    async def test_a_silent_result_is_still_told_to_the_user(self):
        self.replies = ['done "现在是下午三点"\n']
        await self.session.perform(self.engine, '几点了')
        self.notes.say.assert_called_once_with('现在是下午三点')

    async def approve(self, allowed):
        await self.until(lambda: self.session.prompt)
        self.prompt = dict(self.session.prompt)
        self.assertEqual(self.deliver.call_count, 0, 'the action ran before approval')
        self.session.loop = asyncio.get_running_loop()
        self.session.answer('0' * 32, True)
        await asyncio.sleep(.01)
        self.assertIsNotNone(self.session.prompt, 'an answer for another prompt must not count')
        self.session.answer(self.prompt['id'], allowed)

    async def test_risky_action_waits_for_yes(self):
        self.risk.return_value = ('send', '发送')
        self.replies = ['click 10 10 "确定"\n', 'done "已发送"\n']
        task = asyncio.create_task(self.session.perform(self.engine, '发出去'))
        await self.approve(True)
        result = await asyncio.wait_for(task, 5)
        self.assertEqual(result['status'], 'completed')
        self.assertEqual((self.prompt['reason'], self.prompt['detail']), ('send', '发送'))
        self.assertEqual(self.deliver.call_count, 1)

    async def test_unreadable_control_names_are_announced_once_instead_of_skipping_the_check(self):
        self.names.return_value = False
        with patch.object(voice, 'prepare_names', return_value=False) as prepare:
            self.replies = ['click 10 10 "确定"\n', 'click 20 20 "确定"\n', 'done "ok"\n']
            task = asyncio.create_task(self.session.perform(self.engine, '点两下'))
            await self.approve(True)
            result = await asyncio.wait_for(task, 5)
            self.assertEqual((result['status'], self.prompt['reason']), ('completed', 'names'))
            self.assertEqual(self.deliver.call_count, 2)  # asked once, not before every click
            prepare.assert_called_once()

    async def test_a_reviewer_that_answers_with_an_action_does_not_end_the_task(self):
        """Seen with the real DeepSeek model: the review found a wrong result but replied "click x y"."""
        for answers, status, clicks in ((['click 9 9 "确定"', DONE_REVIEW], 'completed', 2),
                                        (['click 9 9 "确定"'] * 3, 'paused', 3), (['I am not sure'], 'paused', 1)):
            with self.subTest(answers=answers):
                self.deliver.reset_mock()
                reviews = list(answers)
                async def review(messages):
                    return LLMCallResult(content=reviews.pop(0))
                self.replies = ['click 10 10 "确定"\ndone "ok"\n'] * 4
                with patch.object(self.engine.llm._inner, 'reflect_low_thinking', review, create=True):
                    result = await asyncio.wait_for(self.session.perform(self.engine, '算一下'), 10)
                self.assertEqual((result['status'], self.deliver.call_count), (status, clicks), result)

    def test_only_plain_screen_actions_count_as_a_correction(self):
        self.assertIn('click 1000 211', voice.correction('click 1000 211'))
        for other in ('', '{"task_completed": true}', 'done "ok"', 'run_bash dir', 'say "hi"', 'click 1 1\nand so on'):
            self.assertIsNone(voice.correction(other), other)

    async def test_no_and_silence_both_stop_the_task(self):
        self.risk.return_value = ('delete', '删除')
        for reply in ('click 10 10 "确定"\n', '{"verb":"confirm","text":"覆盖原文件"}\n'):
            for silent in (False, True):
                with self.subTest(reply=reply, silent=silent), \
                        patch.object(voice, 'CONFIRM_TIMEOUT', .05 if silent else 20):
                    self.session.prompt = None
                    self.replies = [reply]
                    task = asyncio.create_task(self.session.perform(self.engine, '处理文件'))
                    if not silent:
                        await self.approve(False)
                    with self.assertRaises(asyncio.CancelledError):
                        await asyncio.wait_for(task, 5)
                    self.assertTrue(self.session.declined)
                    self.assertEqual(self.deliver.call_count, 0)
                    await self.engine.stop_current('user_stop')

    async def test_a_control_that_changed_while_asking_is_not_pressed(self):
        self.risk.side_effect = [('send', '发送'), ('delete', '删除')]
        self.replies = ['click 10 10 "确定"\n', 'done "停下检查"\n']
        self.engine.cfg.agent.reflect_mode = 'verified'
        with patch.object(self.engine.reflector, 'evaluate', create=True), \
                patch.object(self.engine, '_run_goal', wraps=self.engine._run_goal):
            task = asyncio.create_task(self.session.perform(self.engine, '发出去'))
            await self.approve(True)
            await self.until(lambda: len(self.asked) == 2)
            self.assertEqual(self.deliver.call_count, 0)
            self.assertIn('The screen changed before the action', str(self.asked[1]))
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def test_user_activity_pauses_actions_and_forces_a_new_look(self):
        self.session.settings = Settings(actionSpeed='fast')
        busy = iter([True, True, False] + [False] * 50)
        self.session.activity = SimpleNamespace(poll=lambda: next(busy), disturbed=lambda: True)
        self.replies = ['click 10 10 "确定"\nclick 20 20 "确定"\n', 'click 30 30 "确定"\n', 'done "好了"\n']
        task = asyncio.create_task(self.session.perform(self.engine, '点击按钮'))
        await self.until(lambda: self.session.yielding)
        self.assertEqual(self.deliver.call_count, 0)
        await self.until(lambda: len(self.asked) >= 2, 5)
        self.assertIn('The user was active in this window', str(self.asked[1]))
        await self.until(lambda: self.deliver.call_count == 1, 5)
        self.assertEqual({k: self.deliver.call_args.args[0].args[k] for k in 'xy'}, {'x': 30, 'y': 30})
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    async def test_usage_limit_asks_before_the_next_model_call(self):
        self.session.settings = Settings(actionSpeed='fast', yieldToUser=False, usagePause=1)
        self.usage = {'prompt_tokens': 900, 'completion_tokens': 200}
        self.replies = ['click 10 10 "确定"\n', 'done "ok"\n']
        task = asyncio.create_task(self.session.perform(self.engine, '点击按钮'))
        await self.until(lambda: self.session.prompt, 5)
        self.assertEqual((self.session.prompt['reason'], len(self.asked)), ('usage', 1))
        self.session._resolve(True)
        self.assertEqual((await asyncio.wait_for(task, 5))['status'], 'completed')
        self.assertEqual(self.session.tokens, 2200)

    async def test_settings_change_model_speed_and_prompt_for_the_next_call(self):
        chosen = Settings(model='my-vision', modelSpeed='standard', actionSpeed='deliberate', instructions='回答要简短')
        voice.apply_settings(self.engine, chosen, '- 报告在 D 盘')
        cfg = self.engine.cfg
        self.assertEqual((cfg.llm.model, cfg.agent.reflect_mode, cfg.agent.post_action_settle_ms),
                         ('my-vision', 'smart', 500))
        prompt = self.engine.memory.system_prompt
        for part in ('at most 12 action lines', '回答要简短', '报告在 D 盘', '"verb":"confirm"'):
            self.assertIn(part, prompt)
        voice.apply_settings(self.engine, Settings(memory=False))
        self.assertNotIn('报告在 D 盘', self.engine.memory.system_prompt)
        self.assertNotIn('回答要简短', self.engine.memory.system_prompt)

    async def test_typed_follow_ups_keep_context_only_for_the_same_model(self):
        self.engine.memory.append_user('第一句')
        self.engine.context_until = time.monotonic() + 60
        with patch.object(voice, 'WARM', SimpleNamespace(engine=AsyncMock(return_value=self.engine))), \
                patch.object(voice, 'check_bridge', AsyncMock()):
            def session(**options):
                return voice.VoiceSession(lambda *_: None, memory=self.memory, **options)
            await voice.prepare(session(settings=QUICK, mic=False), None)
            self.assertIn('第一句', str(self.engine.memory.messages()))
            await voice.prepare(session(settings=Settings(model='other'), mic=False), None)
            self.assertNotIn('第一句', str(self.engine.memory.messages()))
            self.engine.memory.append_user('第二句')
            await voice.prepare(session(settings=Settings(model='other'), mic=True), None)
            self.assertNotIn('第二句', str(self.engine.memory.messages()))


class TargetRuntimeTests(RuntimeTests):
    """Naming, relocating and typing, end to end with a scripted model and a fake keypad."""

    async def asyncSetUp(self):
        bounds = 'skydive_agent.actions.windows_executor.get_windows_primary_bounds'
        self.enterContext(patch(bounds, return_value=(0, 0, 1000, 600)))
        await super().asyncSetUp()
        self.engine.cfg.agent.reflect_mode = 'verified'
        self.screen = self.engine.executor.screen = FakeScreen(keypad(), keypad=True, windows=((1, '電卓'), (2, '微信')))
        self.enterContext(patch.object(voice, 'capture', side_effect=big_picture))
        self.deliver.side_effect = self.press
        self.entered = ''

    def press(self, cmd, point):
        if cmd.verb != 'click':
            return True
        name = self.screen.at(*point(cmd.args['x'], cmd.args['y'])).name
        self.entered += {'乗算': '*', 'プラス': '+', 'マイナス': '-', '等号': '=', '小数点': '.'}.get(name, name)
        self.screen.said = [f'表示は {self.entered}']
        return True

    async def go(self, *replies, ask='十二加七'):
        self.replies = list(replies)
        return await asyncio.wait_for(self.session.perform(self.engine, ask, source='text'), 10)

    async def test_the_real_mis_click_1_plus_7_times_equals_is_corrected(self):
        """2026-12-22: the model aimed at 1, +, 7, ×, = while meaning 12 + 7 =; the calculator showed 64."""
        where = {i.name: (i.x, i.y) for i in keypad()}
        wrong = ((where['1'], '1'), (where['プラス'], '2'), (where['7'], '+'), (where['乗算'], '7'), (where['等号'], '='))
        result = await self.go(''.join(f'click {x} {y} "{name}"\n' for (x, y), name in wrong), 'done "19"\n')
        self.assertEqual((result['status'], self.entered), ('completed', '12+7='))
        self.assertIn('at its real position', str(self.asked[1]))

    async def test_without_names_the_same_batch_presses_nothing(self):
        where = {i.name: (i.x, i.y) for i in keypad()}
        self.replies = [''.join('click %d %d\n' % where[n] for n in ('1', 'プラス', '7', '乗算', '等号')), 'noop\n']
        task = asyncio.create_task(self.session.perform(self.engine, '十二加七'))
        await self.until(lambda: len(self.asked) >= 2, 5)
        self.assertEqual(self.entered, '')
        self.assertIn('that point is "1"', str(self.asked[1]))
        self.assertIn('Skipped: an earlier action', str(self.asked[1]))
        self.assertNotIn('red crosshair marks exact landing point', str(self.asked[1]))  # nothing landed anywhere
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    async def test_an_expression_is_typed_in_one_step_and_the_outcome_is_reported(self):
        result = await self.go('type "12+7=" into "電卓"\n', 'done "19"\n')
        self.assertEqual((result['status'], self.entered, len(self.asked)), ('completed', '12+7=', 2))
        self.assertIn('the window now shows: 表示は 12+7=', str(self.asked[1]))

    async def test_a_control_that_moves_while_typing_stops_the_rest(self):
        real = self.press

        def shift(cmd, point):
            real(cmd, point)
            if len(self.entered) == 2:
                self.screen.items = [Control(i.name, i.ident, i.kind, i.x + 40, i.y) for i in self.screen.items]
            return True
        self.deliver.side_effect = shift
        self.replies = ['type "12+7=" into "電卓"\n', 'noop\n']
        task = asyncio.create_task(self.session.perform(self.engine, '十二加七'))
        await self.until(lambda: len(self.asked) >= 2, 5)
        self.assertEqual(self.entered, '12')
        self.assertIn('Stopped after 2 of 5 keys', str(self.asked[1]))
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    async def test_a_changed_window_ends_the_batch(self):
        def opens(cmd, point):
            self.press(cmd, point)
            self.screen.items = [Control('保存', '', 50000, 100, 100)]
            return True
        self.deliver.side_effect = opens
        self.replies = ['click 100 100 "7"\nclick 140 100 "8"\n', 'done "ok"\n']
        self.engine.reflector.evaluate = AsyncMock(side_effect=asyncio.CancelledError)
        await asyncio.gather(self.session.perform(self.engine, '点两下'), return_exceptions=True)
        self.assertEqual(self.entered, '7')

    async def test_a_relocated_or_labelled_send_button_still_needs_approval(self):
        self.risk.side_effect = lambda cmd, point: ('send', '发送') if self.screen.at(
            *point(cmd.args['x'], cmd.args['y'])).name == '发送' else None
        self.screen.items = [Control('保存', '', 50000, 100, 100), Control('发送', '', 50000, 200, 100)]
        self.replies = ['click 100 100 "发送"\n', 'done "已发送"\n']
        task = asyncio.create_task(self.session.perform(self.engine, '发出去'))
        await self.approve(True)
        self.assertEqual((self.prompt['reason'], (await asyncio.wait_for(task, 5))['status']), ('send', 'completed'))
        self.assertEqual(self.entered, '发送')

    async def test_enter_through_every_typing_route_needs_approval(self):
        from guard import risk_of
        self.screen.keypad = False

        def risk(cmd, point):  # the real rule, told which window the text goes to
            return risk_of(cmd, point, window=lambda: (dict(self.screen.open)[self.screen.root], ''))
        self.risk.side_effect = risk
        for reply in ('type "你好\\n" into "微信"\n', '{"verb":"type","text":"你好\\n","into":"微信"}\n', 'press enter\n'):
            with self.subTest(reply=reply):
                self.session.prompt, self.screen.root = None, 2 if reply.startswith('press') else 0
                self.deliver.reset_mock()
                self.replies = [reply]
                task = asyncio.create_task(self.session.perform(self.engine, '发给他'))
                await self.approve(False)
                with self.assertRaises(asyncio.CancelledError):
                    await asyncio.wait_for(task, 5)
                self.assertEqual((self.prompt['reason'], self.deliver.call_count), ('send', 0))
                await self.engine.stop_current('user_stop')

    async def test_text_never_lands_in_a_window_that_was_already_in_front(self):
        self.screen.keypad = False
        for comes_up, root in ((False, 0), (True, 3)):
            with self.subTest(comes_up=comes_up):
                self.deliver.reset_mock(side_effect=True)
                self.screen.open, self.screen.root = [(1, '私人文档')], 0

                def start(path):
                    if comes_up:
                        self.screen.open.insert(0, (3, '记事本'))
                self.replies = ['open_app "notepad"\n', 'type "你好"\n', 'noop\n']
                with patch('os.startfile', side_effect=start):
                    task = asyncio.create_task(self.session.perform(self.engine, '打开记事本写你好'))
                    await self.until(lambda: not self.replies, 8)
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                self.assertEqual((self.deliver.call_count, self.screen.root), (int(comes_up), root))

    async def test_plain_text_reaches_the_named_window_without_asking(self):
        self.screen.keypad = False
        result = await self.go('type "你好" into "微信"\n', 'done "写好了"\n', ask='写你好，先不发')
        self.assertEqual((result['status'], self.screen.root, self.session.prompt), ('completed', 2, None))
        self.assertEqual(self.deliver.call_args.args[0].args, {'text': '你好'})


for _name in [n for n in dir(RuntimeTests) if n.startswith('test_')]:
    if _name not in vars(TargetRuntimeTests):
        setattr(TargetRuntimeTests, _name, None)  # shared set-up only; do not run those tests twice


class BridgeTests(unittest.IsolatedAsyncioTestCase):
    async def test_the_chosen_model_must_be_offered_and_ready(self):
        models = [{'id': 'deepseek-flash', 'ready': True}, {'id': 'my-vision', 'ready': False}, {'id': 'old-style'}]

        def handle(request):
            if request.url.path == '/health':
                self.assertNotIn('authorization', request.headers)
                return httpx.Response(200, json={'ok': True, 'model': 'deepseek-flash'})
            return httpx.Response(200, json={'data': models})
        cfg = voice.configure(AppConfig())
        cfg.llm.api_key_value = 'local-test'
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
            for model in ('deepseek-flash', 'old-style'):
                cfg.llm.model = model
                await voice.check_bridge(http, cfg)
            for model in ('my-vision', 'absent'):
                cfg.llm.model = model
                with self.assertRaisesRegex(voice.Unavailable, 'route'):
                    await voice.check_bridge(http, cfg)
            models[:] = [3]
            with self.assertRaisesRegex(voice.Unavailable, 'bridge'):
                await voice.check_bridge(http, cfg)


if __name__ == '__main__':
    unittest.main()
