import own_home  # noqa: F401  (first: keeps the tests out of the real memory)
import asyncio
import io
import sys
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import httpx
from PIL import Image
from skydive_agent.config import AppConfig
from skydive_agent.types import ActionCommand, ScreenFrame
from skydive_agent.audio.vad import VADEvent
from screens import FakeScreen
import voice
from settings import Settings

real_open_input = voice.open_input


def setUpModule():
    # Whoever is using this computer must not influence the tests, and neither may their saved settings.
    patcher = patch.object(voice, 'load_settings', lambda: Settings(yieldToUser=False, confirm=False))
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)



class VoiceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.states = []
        self.notices = []
        def record(state, error=None, notice=None):
            self.states.append((state, error))
            if notice is not None:
                self.notices.append(notice)
        self.session = voice.VoiceSession(record)
        self.session.adapter = SimpleNamespace(snapshot=lambda: None)
        self.got_audio = asyncio.Event()
        self.submitted = asyncio.Event()
        self.stream = SimpleNamespace(samplerate=24000, active=True, closed=False)
        self.stream.close = lambda: setattr(self.stream, 'closed', True)
        self.stream.abort = lambda: setattr(self.stream, 'active', False)
        self.mic = self.enterContext(patch.object(voice, 'open_input', return_value=self.stream))
        self.enterContext(patch.object(voice, 'desktop_available', return_value=True))
        self.watch = self.enterContext(patch.object(voice, 'watch_escape', return_value=Mock()))
        self.health = self.enterContext(patch.object(httpx.AsyncClient, 'get', return_value=httpx.Response(
            200, request=httpx.Request('GET', 'http://127.0.0.1:8791/health'),
            json={'ok': True, 'provider':'deepseek-account', 'model':'deepseek-flash'})))
        self.submit = AsyncMock(return_value={'status':'completed'})
        self.submit.side_effect = self.submit_once
        self.asr = SimpleNamespace(transcribe=AsyncMock(return_value=SimpleNamespace(text='测试指令')), aclose=AsyncMock())
        self.vad = SimpleNamespace(feed=Mock(return_value=[]), reset=Mock())
        self.executor = SimpleNamespace(execute=AsyncMock(side_effect=self.launch))
        self.launched = True
        self.memory = SimpleNamespace(append_user=Mock(), append_assistant=Mock())
        self.engine = SimpleNamespace(asr=self.asr, vad=self.vad, submit_text=self.submit, executor=self.executor,
                                      memory=self.memory, stop_current=AsyncMock(), aclose=AsyncMock())
        self.prepare = self.enterContext(patch.object(voice, 'prepare', new=AsyncMock(return_value=self.engine)))

    async def submit_once(self, *args, **kwargs):
        self.submitted.set()
        return {'status':'completed'}

    async def launch(self, command, frame):
        if self.launched:
            self.submitted.set()
        return SimpleNamespace(ok=self.launched)

    async def start_session(self):
        self.worker = asyncio.create_task(self.session.run())
        self.addAsyncCleanup(self.shutdown)
        async with asyncio.timeout(1):
            while not self.states and not self.worker.done():
                await asyncio.sleep(0.001)
        self.assertEqual(self.states, [('listening', None)])

    async def shutdown(self):
        self.session.stop()
        await asyncio.wait_for(self.worker, 1)

    def feed(self, kind='speech_end'):
        self.vad.feed.return_value = [VADEvent(kind, b'\0' * 1024, 32)]
        self.mic.call_args.args[0](b'\0' * 1920)

    async def wait_until(self, predicate):
        async with asyncio.timeout(1):
            while not predicate(): await asyncio.sleep(.003)

    async def test_local_handoff_never_plans(self):
        requests = []
        old = self.session.report
        def report(state,error=None,notice=None,handoff=None):
            old(state,error,notice)
            if handoff:
                requests.append(handoff)
                self.session.ack('b'*32,'blocked')
                self.session.ack(handoff['id'],'requested')
        self.session.report = report
        self.asr.transcribe.return_value.text = '发给 DSH：打开计算器'
        await self.start_session(); self.feed()
        await self.wait_until(lambda: len(self.states)>=3)
        self.submit.assert_not_awaited(); self.executor.execute.assert_not_awaited()
        self.assertEqual(len(requests),1)
        self.assertEqual((requests[0]['mode'],requests[0]['text']),('send','打开计算器'))
        self.assertEqual(self.session.feedback,'requested')
        self.assertFalse(self.notices)

    async def test_pause_cancels_handoff(self):
        self.asr.transcribe.return_value.text = '在 DSH 输入：检查'
        self.session.report = lambda state,*args: self.states.append((state,None))
        await self.start_session(); self.feed()
        await self.wait_until(lambda: self.session.pending is not None)
        request_id,_ = self.session.pending
        await self.shutdown()
        self.session.ack(request_id,'draft')
        self.assertFalse(self.session.pending)
        self.submit.assert_not_awaited()

    async def test_lost_receipt_is_uncertain_never_replayed_or_published(self):
        offers = []
        def report(state,error=None,notice=None,handoff=None):
            self.states.append((state,error))
            if notice: self.notices.append(notice)
            if handoff: offers.append(handoff)
        self.session.report = report
        self.asr.transcribe.return_value.text = '发给 DSH：你好'
        await self.start_session()
        with patch.object(voice,'ACK_TIMEOUT',.02,create=True):
            self.feed(); await self.wait_until(lambda: len(self.states)>=3)
        self.assertEqual(len(offers),1)
        self.session.ack(offers[0]['id'],'requested')
        self.assertEqual(self.session.feedback,'uncertain')
        self.assertFalse(self.notices)
        self.submit.assert_not_awaited()

    async def test_release_failure_stops_listening_with_specific_warning(self):
        from ai_target import Target, send_pairs
        target = Target(10,22,(1,3),(1,4),'chatgpt','https://chatgpt.com/c/one',True)
        self.session.adapter = SimpleNamespace(snapshot=lambda:target)
        self.asr.transcribe.return_value.text = '发给 ChatGPT：测试'
        def failed(*_): send_pairs(['down','up'],lambda items: int(len(items)==2))
        with patch.object(voice,'deliver_external',side_effect=failed):
            await self.start_session()
            self.vad.feed.return_value = [VADEvent(k,b'\0'*1024,32) for k in ['speech_start','speech_end']]
            self.mic.call_args.args[0](b'\0'*1920)
            self.assertEqual(await asyncio.wait_for(asyncio.shield(self.worker),1),'release_failed')
            self.assertTrue(self.stream.closed)
            self.submit.assert_not_awaited()

    async def test_handoff_in_progress_before_selection_cannot_inherit_permission(self):
        started,release = asyncio.Event(),asyncio.Event()
        async def transcribe(*_):
            started.set(); await release.wait()
            return SimpleNamespace(text='发给 DSH：不要转交')
        self.asr.transcribe.side_effect = transcribe
        await self.start_session(); self.feed(); await asyncio.wait_for(started.wait(),1)
        self.session.select_once()
        await self.wait_until(lambda: self.session.shot.selecting)
        release.set(); await asyncio.sleep(.03)
        self.assertEqual(self.states,[('listening',None)])
        self.submit.assert_not_awaited()

    async def test_ordinary_command_consumes_unused_one_shot(self):
        from ai_target import Target, OneShot
        a = Target(10,22,(1,3),(1,4),'chatgpt','https://chatgpt.com/c/abc',True)
        self.session.adapter = SimpleNamespace(snapshot=lambda: a)
        self.session.shot = OneShot(clock=Mock(side_effect=[0,3,3,3]+[4]*100))
        await self.start_session()
        self.session.shot.begin(); self.assertTrue(self.session.shot.bind(a))
        self.feed(); await asyncio.wait_for(self.submitted.wait(),1)
        self.assertFalse(self.session.shot.active)

    async def test_negative_request_and_missing_speech_start_do_not_guess_or_retry(self):
        self.asr.transcribe.side_effect = [SimpleNamespace(text=s) for s in ['不要发给 DSH：你好','发给 Claude：你好']]
        await self.start_session()
        for n in range(2):
            self.feed(); await self.wait_until(lambda: len(self.states) >= 3+n*2)
        self.submit.assert_not_awaited(); self.assertFalse(self.notices)
        self.assertEqual(self.session.feedback,'blocked')

    async def test_pin_conversation_before_transcription_and_stop_on_change(self):
        from ai_target import Target
        a = Target(10,22,(1,3),(1,4),'chatgpt','https://chatgpt.com/c/abc',True)
        adapter = SimpleNamespace(target=a,text='',submit=None,button=None)
        adapter.snapshot = lambda: adapter.target
        adapter.inspect = lambda: adapter
        adapter.write = lambda text: setattr(adapter,'text',text)
        self.session.adapter = adapter
        async def change(*args):
            adapter.target = voice.replace(a,page='other')
            return SimpleNamespace(text='发给 ChatGPT：你好')
        self.asr.transcribe.side_effect = change
        await self.start_session()
        self.vad.feed.return_value = [VADEvent(k,b'\0'*1024,32) for k in ['speech_start','speech_end']]
        self.mic.call_args.args[0](b'\0'*1920)
        await self.wait_until(lambda: len(self.states)>=3)
        self.assertEqual(adapter.text,'')
        self.assertEqual(self.session.feedback,'blocked')
        self.submit.assert_not_awaited()
        self.asr.transcribe.side_effect = None
        self.asr.transcribe.return_value = SimpleNamespace(text='在 ChatGPT 输入：你好')
        self.mic.call_args.args[0](b'\0'*1920)
        await self.wait_until(lambda: len(self.states)>=5)
        self.assertEqual(adapter.text,'你好')
        self.assertEqual(self.session.feedback,'draft')

    async def test_armed_selection_drops_audio_and_stops_after_focus_loss(self):
        from ai_target import Target
        a = Target(10,22,(1,3),(1,4),'chatgpt','https://chatgpt.com/c/abc',True)
        self.session.adapter = SimpleNamespace(snapshot=lambda: a)
        await self.start_session()
        self.session.select_once()
        await self.wait_until(lambda: self.session.shot.selecting)
        self.feed(); await asyncio.sleep(.04)
        self.asr.transcribe.assert_not_called(); self.submit.assert_not_awaited()
        self.session.select_once()
        await self.wait_until(lambda: not self.session.shot.selecting)
        self.assertFalse(self.session.shot.active)
        with patch.object(voice,'SELECT_DELAY',0):
            self.session.shot._clock = Mock(side_effect=lambda: time.monotonic()
                                            + (4 if self.session.shot.selecting else 0))
            self.session.select_once()
            await self.wait_until(lambda: self.session.shot.active)
            self.session.adapter.snapshot = lambda: None
            await self.wait_until(lambda: not self.session.shot.active)

    async def test_idle_listening_only_prewarms_a_frame_and_runs_no_task(self):
        self.engine.cfg = SimpleNamespace(agent=SimpleNamespace(watch_max_edge=1280, jpeg_quality=60))
        frame = ScreenFrame(b'preview', 1280, 720, seq=0, ts=time.time())
        with patch.object(voice, 'capture', return_value=frame) as capture:
            await self.start_session()
            async with asyncio.timeout(1):
                while not capture.called:
                    await asyncio.sleep(0.005)
            self.asr.transcribe.assert_not_called()
            self.submit.assert_not_called()
            self.assertEqual(self.executor.execute.await_count, 0)
            self.assertIsNotNone(self.session.shared_frame)

    async def test_complete_command_sent_once_then_no_audio_replay(self):
        await self.start_session()
        self.feed()
        await asyncio.wait_for(self.submitted.wait(), 1)
        await self.shutdown()
        self.feed()
        self.submit.assert_awaited_once_with('测试指令', source='voice', wait=True)
        self.assertIn(('working', None), self.states)
        self.assertTrue(self.stream.closed)
        self.engine.stop_current.assert_awaited_once_with('voice_paused')
        self.engine.aclose.assert_not_awaited()  # the models stay loaded for the next interval
        self.executor.execute.assert_not_called()

    async def test_speech_end_with_only_filler_or_lead_in_does_not_authorize_a_task(self):
        self.asr.transcribe.side_effect = [SimpleNamespace(text=text) for text in ('嗯。', '帮我打开', '帮我把音量调低')]
        await self.start_session()
        for count in range(1, 4):
            self.feed()
            async with asyncio.timeout(1):
                while self.asr.transcribe.await_count < count:
                    await asyncio.sleep(.001)
        await asyncio.wait_for(self.submitted.wait(), 1)
        self.submit.assert_awaited_once_with('帮我把音量调低', source='voice', wait=True)

    async def test_complete_open_request_runs_locally_without_model_or_screenshot(self):
        self.asr.transcribe.return_value = SimpleNamespace(text='请帮我打开记事本吧。')
        with patch.object(voice, 'capture') as capture:
            await self.start_session()
            self.feed()
            await asyncio.wait_for(self.submitted.wait(), 1)
            async with asyncio.timeout(1):
                while self.states[-1] != ('listening', None):
                    await asyncio.sleep(.001)
        command, frame = self.executor.execute.await_args.args
        self.assertEqual((command.verb, command.args, frame), ('open_app', {'text': 'notepad'}, None))
        self.submit.assert_not_called()
        capture.assert_not_called()
        self.memory.append_user.assert_called_once()
        self.assertIn('请帮我打开记事本吧', self.memory.append_user.call_args.args[0])
        self.assertIn(('working', None), self.states)

    async def test_failed_local_open_falls_back_to_the_model(self):
        self.launched = False
        self.asr.transcribe.return_value = SimpleNamespace(text='打开谷歌浏览器')
        await self.start_session()
        self.feed()
        await asyncio.wait_for(self.submitted.wait(), 1)
        self.assertEqual(self.executor.execute.await_args.args[0].args, {'text': 'chrome'})
        self.submit.assert_awaited_once_with('打开谷歌浏览器', source='voice', wait=True)
        self.memory.append_user.assert_not_called()

    async def test_cancel_during_asr(self):
        async def delayed(*_):
            self.got_audio.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                return SimpleNamespace(text='迟到的指令')
        self.asr.transcribe.side_effect = delayed
        await self.start_session()
        self.feed()
        await asyncio.wait_for(self.got_audio.wait(), 1)
        await self.shutdown()
        self.submit.assert_not_called()
        self.assertTrue(self.stream.closed)

    def use_vad(self):
        # The installed Silero VAD with a stub probability: nonzero samples are speech.
        from skydive_agent.audio.vad import SileroVAD
        cfg = AppConfig().vad
        cfg.hangover_ms = 300
        self.vad = SileroVAD(cfg, prob_fn=lambda window: 0.9 if any(window) else 0.1)
        self.engine.vad = self.vad
        self.engine.cfg = SimpleNamespace(vad=cfg)
        self.stream.samplerate = 16000

    async def say(self, *pieces):
        # Feed (speech?, milliseconds) pieces of 16 kHz audio in real order, letting the consumer keep up.
        for voiced, ms in pieces:
            self.mic.call_args.args[0]((b'\x01\x01' if voiced else b'\0\0') * (16 * ms))
            await asyncio.sleep(0.005)

    async def test_recognition_runs_during_the_end_silence_and_only_once(self):
        self.use_vad()
        heard = []
        async def transcribe(pcm, rate):
            heard.append((len(pcm), self.vad.in_speech))
            return SimpleNamespace(text='打开计算器然后算一下十二加七')
        self.asr.transcribe.side_effect = transcribe
        await self.start_session()
        await self.say((True, 480), *[(False, 32)] * 12)
        await asyncio.wait_for(self.submitted.wait(), 1)
        self.submit.assert_awaited_once_with('打开计算器然后算一下十二加七', source='voice', wait=True)
        self.assertEqual(len(heard), 1)
        length, before_end = heard[0]
        self.assertTrue(before_end, 'recognition waited for the end of the hangover')
        self.assertLess(length, 2 * 16 * (480 + 300))

    async def test_speech_that_resumes_after_a_pause_is_recognized_again_in_full(self):
        self.use_vad()
        texts = iter(['打开计算器', '打开计算器然后算一下十二加七'])
        heard = []
        async def transcribe(pcm, rate):
            heard.append(len(pcm))
            return SimpleNamespace(text=next(texts))
        self.asr.transcribe.side_effect = transcribe
        await self.start_session()
        await self.say((True, 320), *[(False, 32)] * 5, (True, 320), *[(False, 32)] * 12)
        await asyncio.wait_for(self.submitted.wait(), 1)
        # The early text of the first half never runs: no local open, and the full request goes to the model.
        self.executor.execute.assert_not_called()
        self.submit.assert_awaited_once_with('打开计算器然后算一下十二加七', source='voice', wait=True)
        self.assertEqual(len(heard), 2)
        self.assertGreater(heard[1], heard[0])

    async def test_pause_during_early_recognition_submits_nothing(self):
        self.use_vad()
        started, cancelled = asyncio.Event(), asyncio.Event()
        async def transcribe(pcm, rate):
            started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.set()
                raise
        self.asr.transcribe.side_effect = transcribe
        await self.start_session()
        await self.say((True, 320), *[(False, 32)] * 4)
        await asyncio.wait_for(started.wait(), 1)
        await self.shutdown()
        self.assertTrue(cancelled.is_set())
        self.submit.assert_not_called()
        self.executor.execute.assert_not_called()

    async def test_close_during_start(self):
        async def init(*args):
            self.session.stop()
            return self.engine
        self.prepare.side_effect = init
        await self.session.run()
        self.mic.assert_not_called()
        self.engine.stop_current.assert_awaited_once_with('voice_paused')
        self.engine.aclose.assert_not_awaited()
        self.assertEqual(self.states, [('stopping', None)])

    async def test_escape_is_armed_before_prewarm(self):
        async def init(*args):
            if self.watch.called:
                self.watch.call_args.args[0]()
            return self.engine
        self.prepare.side_effect = init
        self.stream.active = False
        await self.session.run()
        self.mic.assert_not_called()
        self.watch.return_value.stop.assert_called_once()
        self.assertEqual(self.states, [('stopping', None)])

    async def test_voice_stop_notifies_before_slow_cleanup(self):
        self.asr.transcribe.return_value = SimpleNamespace(text='暂停语音。')
        at_close = []
        async def closing(reason):
            at_close.append((self.states[-1][0], self.stream.closed))
        self.engine.stop_current.side_effect = closing
        await self.start_session()
        self.feed()
        await asyncio.wait_for(self.worker, 1)
        self.assertEqual(at_close, [('stopping', True)])
        self.submit.assert_not_called()

    async def test_device_lost_releases_capture_even_if_task_slow_to_cancel(self):
        cancelled, release = asyncio.Event(), asyncio.Event()
        async def stubborn(*args, **kwargs):
            self.submitted.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.set()
                await release.wait()
        self.submit.side_effect = stubborn
        await self.start_session()
        self.feed()
        await asyncio.wait_for(self.submitted.wait(), 1)
        self.stream.active = False
        try:
            await asyncio.wait_for(cancelled.wait(), 1)
            self.assertEqual(self.states[-1], ('stopping', None))
            self.assertTrue(self.stream.closed)
        finally:
            release.set()
        self.assertEqual(await asyncio.wait_for(self.worker, 1), 'mic')

    async def test_unavailable(self):
        self.mic.side_effect = OSError('private device name')
        self.assertEqual(await self.session.run(), 'mic')
        self.assertNotIn('listening', [s for s, _ in self.states])
        self.assertTrue(self.engine.stop_current.called)

    async def test_bridge_gone_after_prewarm_does_not_start_mic(self):
        self.health.side_effect = httpx.ConnectError('refused')
        self.stream.active = False
        self.assertEqual(await self.session.run(), 'bridge')
        self.mic.assert_not_called()
        self.assertNotIn(('listening', None), self.states)

    async def test_bridge_lost_while_idle_stops_without_waiting_for_speech(self):
        await self.start_session()
        self.health.side_effect = httpx.ReadTimeout('bridge unavailable')
        done, _ = await asyncio.wait({self.worker}, timeout=4.5)
        self.assertIn(self.worker, done, 'still listening without bridge')
        self.assertEqual(self.worker.result(), 'bridge')
        self.assertTrue(self.stream.closed)
        self.assertEqual(self.states[-1], ('stopping', None))
        self.assertTrue(all(c.args == ('http://127.0.0.1:8791/health',) and not c.kwargs
                            for c in self.health.await_args_list))
        self.submit.assert_not_called()

    async def test_pause_during_device_init_never_starts_or_retries(self):
        for phase in ('construct', 'failed_start', 'active'):
            with self.subTest(phase=phase):
                events = []
                session = voice.VoiceSession(lambda *_: None)
                def create(**options):
                    events.append(options['samplerate'])
                    if phase == 'construct':
                        session.stop()
                    def start():
                        events.append('start')
                        session.stop()
                        if phase == 'failed_start':
                            raise ValueError('unsupported format')
                    return SimpleNamespace(start=start, active=True, abort=lambda: events.append('abort'),
                                           close=lambda: events.append('close'))
                driver = SimpleNamespace(query_devices=lambda **kw: {'default_samplerate': 48000},
                                         RawInputStream=create, PortAudioError=OSError)
                with patch.dict(sys.modules, sounddevice=driver), patch.object(voice, 'open_input', real_open_input):
                    outcome = await session.run()
                self.assertEqual([e for e in events if isinstance(e, int)], [24000])
                self.assertEqual(events.count('start'), int(phase != 'construct'))
                self.assertEqual(events[-1], 'close')
                self.assertIsNone(outcome)

    async def test_pause_working(self):
        async def blocked(*args, **kwargs):
            self.submitted.set()
            await asyncio.Event().wait()
        self.submit.side_effect = blocked
        await self.start_session()
        self.feed()
        await asyncio.wait_for(self.submitted.wait(), 1)
        await self.shutdown()
        self.feed()  # sound after a pause is dropped; sound during a task steers it (test_session.py)
        self.assertTrue(self.stream.closed)
        self.assertFalse(self.stream.active)
        self.assertEqual(self.submit.await_count, 1)
        self.engine.stop_current.assert_awaited_once_with('voice_paused')

    async def test_locked_or_missing_model_never_opens_stream(self):
        with patch.object(voice, 'desktop_available', return_value=False):
            self.assertEqual(await self.session.run(), 'locked')
        for code in ['bridge', 'model']:
            self.prepare.side_effect = voice.Unavailable(code)
            session = voice.VoiceSession(lambda state, *_: self.assertEqual(state, 'stopping'))
            self.assertEqual(await session.run(), code)
        self.mic.assert_not_called()

    async def test_thread_reports_failure_only_after_teardown(self):
        self.mic.side_effect = OSError('private')
        ended = threading.Event()
        def notify(state, error=None):
            self.states.append((state, error, self.engine.stop_current.await_count))
            if state == 'paused':
                ended.set()
        voice.VoiceSession(notify).start()
        self.assertTrue(await asyncio.to_thread(ended.wait, 2))
        self.assertEqual(self.states, [('stopping', None, 0), ('paused', 'mic', 1)])

    async def test_model_failure_returns_a_draftable_notice_but_success_does_not(self):
        self.submit.side_effect = None
        self.submit.return_value = {'status': 'max_steps', 'steps': [{'actions': [
            {'ok': False, 'raw': 'click 500 500', 'error': 'target not found'}]}],
            'last_reflection': {'next_action_plan': '重新定位按钮'}}
        await self.start_session()
        self.feed()
        async with asyncio.timeout(1):
            while not self.notices:
                await asyncio.sleep(0.002)
        notice = self.notices[-1]
        self.assertIn('达到本轮最大步数上限', notice['text'])
        self.assertIn('重新定位按钮', notice['text'])
        self.assertEqual(self.states[-1], ('listening', None))
        self.assertEqual(self.submit.await_count, 1)

    async def test_thrown_task_error_is_reported_as_editable_reason(self):
        self.submit.side_effect = RuntimeError('bridge closed')
        await self.start_session()
        self.feed()
        async with asyncio.timeout(1):
            while not self.notices:
                await asyncio.sleep(0.002)
        self.assertEqual(self.notices[-1]['status'], 'error')
        self.assertIn('bridge closed', self.notices[-1]['text'])

    async def test_shared_frame_is_for_the_first_model_screenshot_only_and_expires(self):
        session = voice.VoiceSession(lambda *_: None)
        frame = ScreenFrame(b'frame', 1280, 720, seq=7, ts=time.time())
        session.shared_frame, session.shared_at, session.shared_taken = frame, time.monotonic(), False
        got = session.take_shared_frame(99)
        self.assertEqual((got.seq, got.jpeg_bytes), (99, b'frame'))
        self.assertIsNone(session.take_shared_frame(100))
        session.shared_frame, session.shared_at, session.shared_taken = frame, time.monotonic() - 5, False
        self.assertIsNone(session.take_shared_frame(101))
        self.assertIsNone(session.take_shared_frame(102))

    async def test_listening_prefetches_without_running_working_task_and_releases_overlay(self):
        self.engine.cfg = SimpleNamespace(agent=SimpleNamespace(watch_max_edge=1280, jpeg_quality=60))
        cursor = Mock()
        cursor.suspend.return_value = True
        self.session.cursor = cursor
        frame = ScreenFrame(b'preview', 1280, 720, seq=0, ts=time.time())
        with patch.object(voice, 'capture', return_value=frame) as capture:
            self.session._refresh_shared(self.engine)
            capture.assert_called_once_with(self.engine.cfg, 1)
            self.assertIs(self.session.shared_frame, frame)
            cursor.suspend.assert_called_once_with()
            cursor.resume.assert_called_once_with()
            self.session.working.set()
            self.session._refresh_shared(self.engine)
            capture.assert_called_once()
            self.assertNotEqual(cursor.resume.call_count, 0)
            self.session.working.clear()

    async def test_listening_frame_loop_stops_capturing_during_the_task(self):
        self.engine.cfg = SimpleNamespace(agent=SimpleNamespace(watch_max_edge=1280, jpeg_quality=60))
        release = asyncio.Event()
        async def slow_submit(*args, **kwargs):
            self.submitted.set()
            await release.wait()
            return {'status': 'completed'}
        self.submit.side_effect = slow_submit
        with patch.object(voice, 'capture',
                          side_effect=lambda cfg, seq: ScreenFrame(b'preview', 1280, 720, seq=seq,
                ts=time.time())) as capture:
            await self.start_session()
            async with asyncio.timeout(1):
                while self.session.shared_frame is None:
                    await asyncio.sleep(0.005)
            self.feed()
            await asyncio.wait_for(self.submitted.wait(), 1)
            during = capture.call_count
            await asyncio.sleep(0.9)
            self.assertEqual(capture.call_count, during,
                             'working task must take fresh frames only through its own steps')
            release.set()
            async with asyncio.timeout(1):
                while self.states[-1] != ('listening', None):
                    await asyncio.sleep(0.005)
            async with asyncio.timeout(1):
                while capture.call_count <= during:
                    await asyncio.sleep(0.005)
        self.assertEqual(self.submit.await_count, 1)


class InstantTests(unittest.TestCase):
    def test_complete_open_requests_map_to_local_targets(self):
        cases = {
            '打开计算器。': ('open_app', 'calculator'),
            '请帮我打开记事本吧': ('open_app', 'notepad'),
            '打开 B 站': ('open_url', 'https://www.bilibili.com'),
            '帮我打开哔哩哔哩网站。': ('open_url', 'https://www.bilibili.com'),
            'Open the calculator.': ('open_app', 'calculator'),
            '启动Edge浏览器': ('open_app', 'edge'),
            '打开谷歌浏览器': ('open_app', 'chrome'),
            '打开百度': ('open_url', 'https://www.baidu.com'),
        }
        for phrase, (verb, target) in cases.items():
            with self.subTest(phrase=phrase):
                command = voice.instant_command(phrase)
                self.assertEqual((command.verb, command.args['text']), (verb, target))

    def test_anything_else_goes_to_the_model(self):
        for phrase in ('打开计算器然后算一下12加7', '打开设置', '打开', '计算器', '关闭计算器', '打开计算器里的历史记录',
                       '帮我打开一个新的标签页', 'open calc & echo test', '打开 cmd', '打开网站'):
            with self.subTest(phrase=phrase):
                self.assertIsNone(voice.instant_command(phrase))

    def test_windows_prompt_allows_only_short_visible_batches(self):
        from skydive_agent.agent.prompts import SHARED_SYSTEM_PROMPT
        prompt = voice.windows_prompt(SHARED_SYSTEM_PROMPT)
        self.assertNotIn('1-action-per-step', prompt)
        self.assertIn('at most 12 action lines', prompt)
        self.assertEqual(prompt.count('\n'), SHARED_SYSTEM_PROMPT.count('\n'))


class WarmTests(unittest.IsolatedAsyncioTestCase):
    def dirty_engine(self):
        return SimpleNamespace(cfg=None, memory=Mock(), vad=Mock(), _latest_frame=object(),
                               _live_stream_frames=[object()], _early_instant_history={'old'})

    async def test_models_load_once_and_each_interval_starts_fresh(self):
        engine = self.dirty_engine()
        load = AsyncMock(side_effect=[voice.Unavailable('model'), engine])
        session = voice.VoiceSession(lambda *_: None)
        with patch.object(voice, 'WARM', voice.Warm()), patch.object(voice, 'load', load), \
             patch.object(voice, 'check_bridge', AsyncMock()), patch.object(voice, 'desktop_available',
                return_value=True):
            with self.assertRaises(voice.Unavailable):
                await voice.prepare(session, None)
            for interval in range(1, 3):
                self.assertIs(await voice.prepare(session, None), engine)
                self.assertIsNone(engine._latest_frame)
                self.assertEqual((engine._live_stream_frames, engine._early_instant_history), ([], set()))
                self.assertEqual(engine.memory.clear.call_count, interval)
                engine._latest_frame = object()
        self.assertEqual(load.await_count, 2)  # one failed attempt is retried, then the load is reused

    async def test_pause_during_cold_load_keeps_loading_for_the_next_interval(self):
        engine, gate = self.dirty_engine(), asyncio.Event()
        async def slow():
            await gate.wait()
            return engine
        warm = voice.Warm()
        with patch.object(voice, 'load', new=AsyncMock(side_effect=slow)) as load:
            waiting = asyncio.ensure_future(warm.engine())
            await asyncio.sleep(0)
            waiting.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await waiting
            gate.set()
            self.assertIs(await warm.engine(), engine)
        self.assertEqual(load.await_count, 1)


class IntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_installed_runtime_only_captures_for_authorized_goal(self):
        # Real installed runtime and in-memory history; no network, device, desktop or input.
        cfg = AppConfig()
        cfg.vad.backend = 'energy'
        cfg.llm.fallback_base_url = 'https://example.invalid'
        cfg = voice.configure(cfg)
        self.assertFalse(cfg.agent.allow_slow_bash)
        self.assertFalse(cfg.agent.proactive_screen_watch)
        self.assertFalse(cfg.agent.early_action_on_partial)
        self.assertFalse(cfg.context.restore_recent_memory)
        self.assertFalse(cfg.llm.fallback_base_url)
        self.assertEqual(cfg.llm.model, 'deepseek-flash')
        self.assertEqual(cfg.agent.reflect_mode, 'verified')
        memory = io.BytesIO()
        Image.new('RGB', (48, 32), 'white').save(memory, 'JPEG')
        frame = ScreenFrame(memory.getvalue(), 48, 32, seq=1)
        started = []
        class Model:
            last_usage = {}
            last_ttft_ms = None
            async def detect_max_model_len(self): return None
            async def stream_fast_action(self, messages):
                started.append(len(messages))
                yield 'say "测试"\ndone\n'
        session = voice.VoiceSession(lambda *_: None)
        with patch.object(voice, 'capture', return_value=frame) as capture, \
             patch.object(voice, 'desktop_available', return_value=True), \
             patch('pathlib.Path.write_bytes', side_effect=AssertionError('unexpected screenshot file')), \
             patch('skydive_agent.context.history_store.HistoryStore.__init__',
                   side_effect=AssertionError('disk history')):
            engine = voice.make_engine(cfg, Mock(), llm=Model())
            self.assertIn('at most 12 action lines', engine.memory.system_prompt)
            self.assertIsNone(engine.latest_frame)
            capture.assert_not_called()
            with self.assertRaises(asyncio.CancelledError):
                engine.capture_now()
            result = await session.perform(engine, '请回答测试')
            self.assertEqual(result['status'], 'completed')
            self.assertEqual(len(started), 1)
            self.assertTrue(capture.called)
            with self.assertRaises(asyncio.CancelledError):
                engine.capture_now()
            self.assertIsNone(engine.history.time_bounds())
            self.assertFalse(engine.history.recall_window().frames)
            await engine.aclose()

    async def test_local_open_needs_an_interval_and_is_remembered_for_follow_ups(self):
        cfg = voice.configure(AppConfig())
        cfg.vad.backend = 'energy'
        class Model:
            last_usage = {}
            last_ttft_ms = None
            async def detect_max_model_len(self): return None
            async def stream_fast_action(self, messages):
                raise AssertionError('model called for a local open')
                yield
        session = voice.VoiceSession(lambda *_: None)
        command = voice.instant_command('打开计算器')
        with patch.object(voice, 'capture') as capture, patch('os.startfile') as launch, \
             patch.object(voice, 'desktop_available', return_value=True):
            engine = voice.make_engine(cfg, Mock(), llm=Model())
            with self.assertRaises(asyncio.CancelledError):
                await engine.executor.execute(command, None)  # outside a listening interval
            launch.assert_not_called()
            result = await session.perform(engine, '打开计算器', command)
            await engine.aclose()
        self.assertEqual(result['status'], 'completed')
        launch.assert_called_once_with('calc.exe')
        capture.assert_not_called()
        self.assertIn('打开计算器', str(engine.memory.messages()))

    async def test_verified_done_skips_the_repeat_check_but_a_blind_done_is_checked(self):
        from skydive_agent.actions import background_input as bg
        from skydive_agent.llm.client import LLMCallResult
        cfg = voice.configure(AppConfig())
        cfg.vad.backend = 'energy'
        def snapshot(cfg, seq):
            memory = io.BytesIO()
            Image.new('RGB', (48, 32), 'white').save(memory, 'JPEG')
            return ScreenFrame(memory.getvalue(), 48, 32, seq=seq)
        for replies, checks in ((['click 10 10 "确定"\n', 'done "ok"\n'], 0), (['click 10 10 "确定"\ndone "ok"\n'], 1)):
            with self.subTest(replies=replies):
                fast, slow = [], []
                class Model:
                    last_usage = {}
                    last_ttft_ms = None
                    async def detect_max_model_len(self): return None
                    async def stream_fast_action(self, messages):
                        fast.append(len(messages))
                        yield replies[len(fast) - 1]
                    async def reflect_low_thinking(self, messages):
                        slow.append(len(messages))
                        return LLMCallResult('{"task_completed": true, "should_continue": false, "next_action_plan": ""}')
                session = voice.VoiceSession(lambda *_: None)
                with patch.object(voice, 'capture', side_effect=snapshot), \
                     patch.object(voice, 'desktop_available', return_value=True), \
                     patch.object(bg, 'execute', return_value=True) as deliver:
                    engine = voice.make_engine(cfg, Mock(), llm=Model())
                    engine.executor.screen = FakeScreen()
                    result = await session.perform(engine, '点击按钮')
                    await engine.aclose()
                self.assertEqual(result['status'], 'completed')
                self.assertEqual(deliver.call_count, 1)
                self.assertEqual((len(fast), len(slow)), (len(replies), checks))

    async def test_stop_or_unsupported_action_cannot_use_foreground_or_shell(self):
        from skydive_agent.actions import background_input as bg
        from skydive_agent.actions.windows_executor import WindowsExecutor
        session = voice.VoiceSession(lambda *_: None)
        actions = voice.background_executor('pixel')
        session.working.set()
        token = voice.CURRENT.set(session)
        self.addCleanup(voice.CURRENT.reset, token)
        with patch.object(voice, 'desktop_available', return_value=True), \
             patch.object(bg, 'execute', return_value=False) as deliver, \
             patch.object(WindowsExecutor, '_send_inputs') as send, \
             patch('os.startfile') as launch, patch('asyncio.create_subprocess_exec') as shell:
            actions.screen, session.names = FakeScreen(), True
            for verb, args in [('open_app',{'text':'calc & echo test'}), ('open_url',{'text':'file:///C:/'}),
                               ('mouse_down',{'x':1,'y':1}), ('click',{'x':1,'y':1})]:
                result = await actions.execute(ActionCommand(verb, args, f'{verb} 1 1 "确定"'), None)
                self.assertFalse(result.ok)
            shell.assert_not_called()
            launch.assert_not_called()
            send.assert_not_called()
            self.assertEqual(deliver.call_count, 1)
            deliver.return_value, session.halted = True, False  # a new turn
            self.assertTrue((await actions.execute(ActionCommand('click',{'x':2,'y':3}, 'click 2 3 "确定"'), None)).ok)
            session.stop()
            with self.assertRaises(asyncio.CancelledError):
                await actions.execute(ActionCommand('click', {'x':1,'y':1}, 'click'), None)
            self.assertEqual(deliver.call_count, 2)

    def test_incomplete_notice_explains_failed_action_without_claiming_success(self):
        self.assertIsNone(voice.incomplete_notice('打开计算器', {'status': 'completed'}))
        notice = voice.incomplete_notice('把文件\n保存到桌面', {
            'status': 'max_steps',
            'steps': [{'actions': [
                {'ok': False, 'raw': 'click 999 999', 'error': 'not found'},
                {'ok': True, 'raw': 'type "abc"', 'error': None},
            ]}],
            'last_reflection': {'next_action_plan': '再点击“保存”按钮'},
        })
        self.assertEqual(notice['status'], 'max_steps')
        self.assertEqual(notice['goal'], '把文件 保存到桌面')
        self.assertRegex(notice['id'], r'^[a-f0-9]{32}$')
        for part in ('刚才的语音指令', '没有完成', '达到本轮最大步数上限', 'click 999 999', 'not found', '再点击“保存”按钮'):
            self.assertIn(part, notice['text'])
        self.assertNotIn('type "abc"', notice['text'])

    async def test_taskbar_pin_resolution_precedes_generic_open_aliases(self):
        apps = Mock()
        apps.resolve.return_value = object()
        command = voice.instant_command('请帮我打开微信吧。', apps)
        self.assertEqual((command.verb, command.args), ('open_app', {'text': '微信'}))
        apps.resolve.assert_called_once_with('微信')
        self.assertIsNone(voice.instant_command('打开未知应用', Mock(resolve=Mock(return_value=None))))
