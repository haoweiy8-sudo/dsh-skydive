"""Waiting that was removed or shortened, and the checks that must survive it."""
import own_home  # noqa: F401  (first: keeps the tests out of the real memory)
import asyncio
import threading
import time
import unittest
from unittest.mock import AsyncMock, patch

import targets
import voice
from settings import Settings
from targets import Control
from test_session import RuntimeTests as _Runtime, big_picture, picture

SLOW = Settings(actionSpeed='balanced', yieldToUser=False)


class SpeedTests(_Runtime):
    async def asyncSetUp(self):
        bounds = 'skydive_agent.actions.windows_executor.get_windows_primary_bounds'
        self.enterContext(patch(bounds, return_value=(0, 0, 1000, 600)))
        await super().asyncSetUp()
        self.engine.cfg.agent.reflect_mode = 'verified'
        self.screen = self.engine.executor.screen

    async def run_task(self, *replies):
        self.replies = list(replies)
        return await asyncio.wait_for(self.session.perform(self.engine, '点击按钮'), 10)

    async def test_windows_are_read_while_the_screenshot_is_taken(self):
        reading, overlap = threading.Event(), []

        def facts(screen):
            reading.set()
            return 'Windows: one'

        def shot(cfg, seq):
            overlap.append(reading.wait(1))
            return picture(cfg, seq)
        with patch.object(targets, 'typing_facts', side_effect=facts) as read, patch.object(voice, 'capture',
                side_effect=shot):
            await self.run_task('click 10 10 "确定"\n', 'done "ok"\n')
        self.assertTrue(overlap and all(overlap))
        self.assertEqual(len(self.asked), 2)
        for messages in self.asked:
            self.assertIn('Windows: one', str(messages[-1]))
        self.assertLessEqual(read.call_count, len(overlap))

    async def test_old_facts_are_read_again_and_a_failed_read_is_no_obstacle(self):
        messages = [{'role': 'user', 'content': 'go'}]
        self.session.screen = self.screen
        with patch.object(targets, 'typing_facts', return_value='new'):
            old = voice._FACTS.submit(lambda: 'old')
            self.session.facts = time.monotonic() - 5, old
            self.assertIn('new', (await voice.with_facts(self.session, messages))[-1]['content'])
            self.session.facts = time.monotonic(), old
            self.assertIn('old', (await voice.with_facts(self.session, messages))[-1]['content'])
            self.assertIsNone(self.session.facts, 'facts belong to one request')
            self.session.facts = time.monotonic(), voice._FACTS.submit(lambda: 1 / 0)
            self.assertEqual(await voice.with_facts(self.session, messages), messages)
            self.session.reviewing = True
            voice.scan_facts(self.session)
            self.assertIsNone(self.session.facts)

    async def test_pause_counts_from_the_last_action_not_from_the_model_reply(self):
        self.session.settings = Settings(actionSpeed='deliberate', yieldToUser=False)
        self.session.working.set()

        async def turn():
            start = time.monotonic()
            await self.session.take_turn()
            return time.monotonic() - start
        self.assertLess(await turn(), .06)
        self.session.acted_at = time.monotonic()
        self.assertGreater(await turn(), .45)
        self.assertLess(Settings().pace, .05, 'the default hardly waits')

    async def act(self, text='click 10 10 "确定"', frame=None):
        from skydive_agent.actions.parser import parse_action_line
        self.session.working.set()
        token = voice.CURRENT.set(self.session)
        self.addCleanup(voice.CURRENT.reset, token)
        if frame is None:
            frame = picture(None, 1)
            self.session.remember_layout(frame, [])
        return await self.engine.executor.execute(parse_action_line(text), frame)

    async def test_checks_after_a_click_are_part_of_the_wait_before_the_screenshot(self):
        self.session.settings = SLOW
        self.assertTrue((await self.act()).ok)
        left = self.engine.cfg.agent.post_action_settle_ms
        self.assertLess(left, SLOW.settle_ms - 60)
        spent = (time.monotonic() - self.session.acted_at) * 1000
        self.assertGreaterEqual(left + spent + 5, SLOW.settle_ms, 'the full time since the action must still pass')

    async def test_a_click_that_changes_the_window_gets_the_full_wait(self):
        self.session.settings = SLOW

        def opens(cmd, point):
            self.screen.open = [(9, '新窗口'), *self.screen.open]
            return True
        self.deliver.side_effect = opens
        self.assertTrue((await self.act()).ok)
        self.assertEqual(self.session.changed, 'click')
        self.assertGreater(self.engine.cfg.agent.post_action_settle_ms, SLOW.settle_ms - 40)

    async def test_opening_waits_for_the_window_and_no_longer(self):
        for appears in (True, False):
            with self.subTest(appears=appears), patch.object(voice, 'OPEN_WAIT_S', .5):
                self.screen.open = [(1, '窗口')]

                def start(path):
                    if appears:
                        threading.Timer(.15, lambda: self.screen.open.insert(0, (3, '记事本'))).start()
                began = time.monotonic()
                with patch('os.startfile', side_effect=start):
                    self.assertTrue((await self.act('open_app "notepad"')).ok)
                took = time.monotonic() - began
                self.assertTrue(.14 < took < .4 if appears else .5 <= took < 1.1, took)

    async def test_instant_open_does_not_wait_for_the_window(self):
        began = time.monotonic()
        with patch('os.startfile'):
            await self.session.perform(self.engine, '打开计算器', voice.instant_command('打开计算器'))
        self.assertLess(time.monotonic() - began, .6)

    async def test_plain_click_looks_once_and_an_approved_one_twice(self):
        with patch.object(targets, 'aim', wraps=targets.aim) as aim:
            self.assertTrue((await self.act()).ok)
            self.assertEqual(aim.call_count, 1)
            aim.reset_mock()
            self.risk.return_value = ('send', '发送')
            self.session.ask = self.yes
            self.assertTrue((await self.act()).ok)
            self.assertEqual(aim.call_count, 2)

    async def yes(self, reason, detail):
        self.session.asked += 1
        return True

    async def test_a_slow_look_is_repeated(self):
        real = targets.aim

        def slow(*args, **options):
            time.sleep(.3)
            return real(*args, **options)
        with patch.object(targets, 'aim', side_effect=slow) as aim:
            self.assertTrue((await self.act()).ok)
        self.assertEqual(aim.call_count, 2)

    async def test_a_window_that_moves_during_the_checks_is_not_clicked(self):
        frame = picture(None, 1)
        box, moved = [(1, (0, 0, 5000, 5000))], [(1, (40, 0, 5040, 5000))]
        self.session.remember_layout(frame, box)
        self.screen.boxes = box

        def risk(cmd, point):
            time.sleep(.05)  # after the name was checked
            self.screen.boxes = moved
        self.risk.side_effect = risk
        result = await self.act(frame=frame)
        self.assertFalse(result.ok)
        self.assertIn('moved since the screenshot', result.error)
        self.deliver.assert_not_called()

    async def test_risk_is_judged_for_the_control_that_is_really_pressed(self):
        """The early look is at the model's point; a control found elsewhere is judged at its own place."""
        self.screen.items = [Control('保存', '', 50000, 100, 100), Control('发送', '', 50000, 200, 100)]
        seen = []
        self.risk.side_effect = lambda cmd, point: seen.append(point(cmd.args['x'], cmd.args['y'])) or None
        self.session.ask = AsyncMock(return_value=False)
        with self.assertRaises(asyncio.CancelledError):  # the caption "发送" asks, and the answer is no
            frame = big_picture(None, 1)
            self.session.remember_layout(frame, [])
            await self.act('click 100 100 "发送"', frame)
        self.assertEqual(self.session.ask.await_args.args[0], 'send')
        self.assertTrue(any(abs(x - 200) <= 10 for x, _ in seen), seen)
        self.deliver.assert_not_called()

    def test_rules_ask_for_few_turns_and_keep_the_limits(self):
        for part in ('as FEW turns as possible', 'at most 12 action lines', 'always alone in its turn',
                     'Do not add `done`',
                     'steps that NAME their target and give no X and Y', 'Never guess such a name', 'after a scroll or drag'):
            self.assertIn(part, voice.BATCH_RULE)
        self.assertIn('one `open_url` with the complete address', voice.WINDOWS_RULES)


for _name in [n for n in dir(_Runtime) if n.startswith('test_')]:
    if _name not in vars(SpeedTests):
        setattr(SpeedTests, _name, None)  # shared set-up only
del _Runtime

if __name__ == '__main__':
    unittest.main()
