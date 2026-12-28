"""Long tasks: a model service that stumbles, a bridge that is busy, notes, waiting, and many steps."""
import own_home  # noqa: F401  (first: keeps the tests out of the real memory)
import asyncio
import io
import time
import unittest
from unittest.mock import patch

import httpx
from PIL import Image, ImageDraw
from skydive_agent.llm.client import LLMCallResult
from skydive_agent.types import ScreenFrame

import targets
import voice
from settings import Settings
from targets import Control
from test_session import RuntimeTests as _Runtime, SessionTests as _Session


class LongTaskTests(_Runtime):
    async def asyncSetUp(self):
        bounds = 'skydive_agent.actions.windows_executor.get_windows_primary_bounds'
        self.enterContext(patch(bounds, return_value=(0, 0, 1000, 600)))
        self.enterContext(patch.object(voice, 'RETRY_WAITS_S', (0, 0, 0), create=True))
        await super().asyncSetUp()
        self.engine.cfg.agent.reflect_mode = 'verified'
        self.screen = self.engine.executor.screen
        self.page, self.reviews = 1, []
        self.screen.boxes = [(1, (0, 0, 1000, 600))]
        self.enterContext(patch.object(voice, 'capture', side_effect=self.photo))
        self.deliver.side_effect = self.press
        self.goal = 48
        inner = self.engine.llm._inner
        self.script = None

        async def stream(messages):
            self.asked.append(messages)
            inner.last_usage = self.usage
            reply = self.script(messages) if self.script else self.replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            for part in reply if isinstance(reply, list) else [reply]:
                if isinstance(part, Exception):
                    raise part
                yield part
        inner.stream_fast_action = stream

        async def review(messages):
            self.reviews.append(messages)
            done = self.page >= self.goal
            return LLMCallResult('{"task_completed": %s, "should_continue": %s, "next_action_plan": "继续"}' % (
                str(done).lower(), str(not done).lower()))
        inner.reflect_low_thinking = review

    def photo(self, cfg, seq):
        picture = Image.new('RGB', (1000, 600), 'white')
        ImageDraw.Draw(picture).rectangle((300, 200, 300 + self.page * 6, 240), fill='black')
        memory = io.BytesIO()
        picture.save(memory, 'JPEG')
        return ScreenFrame(memory.getvalue(), 1000, 600, seq=seq)

    def press(self, cmd, point):
        if cmd.verb == 'click' and self.moves:
            self.page += 1
        return True
    moves = True

    async def go(self, limit=60):
        return await asyncio.wait_for(self.session.perform(self.engine, '一页页点到最后', source='text'), limit)

    def last(self, messages):
        return str(messages[-1])

    async def test_48_pages_are_finished_without_a_review_every_second_page(self):
        self.script = lambda m: 'click 100 100 "确定"\n' if self.page < self.goal else 'done "完成"\n'
        result = await self.go()
        self.assertEqual((result['status'], self.page), ('completed', 48))
        self.assertLessEqual(len(self.reviews), 5)

    async def test_the_end_of_a_long_task_is_checked_by_a_reviewer(self):
        self.goal = 30
        self.script = lambda m: 'click 100 100 "确定"\n' if self.page < (30 if self.reviews and self.page >= 20
                else 20) else 'done "完成"\n'
        self.session._engine = self.engine
        self.assertEqual(((await self.go())['status'], self.page), ('completed', 30), 'it said done on page 20')

    async def test_the_brief_and_the_progress_line_come_back_with_every_request(self):
        self.goal = 3
        self.replies = ['{"verb":"brief","text":"目标：点到第 3 页；完成标准：页码是 3"}\n{"verb":"note","key":"progress","text":"第 1 页"}\nclick 100 100 "确定"\n',
                        '{"verb":"note","key":"progress","text":"第 2 页"}\nclick 100 100 "确定"\n', 'done "完成"\n']
        self.assertEqual((await self.go())['status'], 'completed')
        self.assertNotIn('完成标准：页码是 3', self.last(self.asked[0]))
        for messages, page in ((self.asked[1], 1), (self.asked[2], 2)):
            self.assertIn('完成标准：页码是 3', self.last(messages))
            self.assertIn(f'[progress] 第 {page} 页', self.last(messages))
        self.assertNotIn('第 1 页', self.last(self.asked[2]).split('Your brief')[1])

    async def test_a_button_without_effect_is_still_noticed(self):
        self.moves = False
        self.script = lambda m: 'click 100 100 "确定"\n' if not self.reviews else 'done "没有反应"\n'
        await self.go()
        self.assertLessEqual(self.deliver.call_count, 3)
        self.assertGreaterEqual(len(self.reviews), 1)

    async def test_a_stumbling_model_service_does_not_end_the_task(self):
        for error in (RuntimeError('Fast action LLM HTTP 429: busy'), RuntimeError('Fast action LLM HTTP 502: bad'),
                      httpx.ReadTimeout('slow'), httpx.RemoteProtocolError('closed')):
            with self.subTest(error=error):
                self.page, self.goal = 1, 2
                self.replies = ['click 100 100 "确定"\n', error, 'done "完成"\n']
                self.assertEqual((await self.go())['status'], 'completed')
                self.assertEqual(self.page, 2)

    async def test_a_reply_that_breaks_off_keeps_whole_lines_and_drops_the_half_one(self):
        self.goal = 2
        self.replies = [['click 100 100 "确定"\n', 'type "半句', RuntimeError('Fast action LLM stream error')],
                        'done "完成"\n']
        result = await self.go()
        self.assertEqual((result['status'], self.page), ('completed', 2))
        self.assertEqual([c.args[0].verb for c in self.deliver.call_args_list], ['click'])

    async def test_refusals_are_not_retried(self):
        for text in ('Fast action LLM HTTP 400: bad', 'Fast action LLM HTTP 401: no', 'Fast action LLM HTTP 404: none'):
            with self.subTest(text=text):
                self.asked.clear()
                self.replies = [RuntimeError(text)] * 5
                self.assertEqual((await self.go())['status'], 'error')
                self.assertEqual(len(self.asked), 1)

    async def test_a_service_that_stays_away_ends_the_task_after_a_few_tries(self):
        self.replies = [RuntimeError('Fast action LLM HTTP 502: bad')] * 9
        self.assertEqual((await self.go())['status'], 'error')
        self.assertEqual(len(self.asked), 4)

    async def test_an_empty_account_is_not_retried(self):
        self.replies = [RuntimeError('Fast action LLM HTTP 502: {"code":"ACCOUNT_QUOTA"}')] * 5
        self.assertEqual((await self.go())['status'], 'error')
        self.assertEqual(len(self.asked), 1)

    async def test_notes_outlive_the_screenshots(self):
        def script(messages):
            if self.page < self.goal:
                note = '{"verb":"note","text":"核对码是 K4037"}\n' if self.page == 3 else ''
                return note + 'click 100 100 "确定"\n'
            return 'done "完成"\n'
        self.script = script
        self.goal = 40
        self.engine.memory.cfg.max_tokens = self.engine.memory._effective_max_tokens = 32768  # as installed
        self.assertEqual((await self.go())['status'], 'completed')
        self.assertIn('K4037', self.last(self.asked[-1]))
        self.assertNotIn('K4037', self.last(self.asked[1]))
        self.assertGreater(self.engine.memory.stats()['evicted_turns'], 0, 'the test must be long enough to forget')

    async def test_notes_are_bounded_and_belong_to_one_task(self):
        for n in range(60):
            self.session.note(f'第 {n} 条 ' + '长' * 300)
        self.assertLessEqual(sum(map(len, self.session.jotted)), voice.NOTES_MAX)
        self.assertIn('第 59 条', self.session.jotted[-1])
        self.session.note('  ')
        self.assertIn('第 59 条', self.session.jotted[-1])
        self.goal = 1
        self.replies = ['done "完成"\n']
        await self.go()
        self.assertNotIn('第 59 条', self.last(self.asked[-1]))

    async def test_waiting_for_a_text_takes_one_turn(self):
        self.goal = 1
        for appears, words in ((True, 'is on the screen now'), (False, 'did not appear')):
            with self.subTest(appears=appears):
                self.asked.clear()
                self.screen.said = []
                self.replies = ['{"verb":"wait_for","text":"报表已生成","ms":600}\nclick 100 100 "确定"\n', 'done "完成"\n']
                task = asyncio.create_task(self.go())
                await self.until(lambda: self.asked)
                await asyncio.sleep(.2)
                if appears:
                    self.screen.said = ['报表已生成']
                began = time.monotonic()
                await task
                self.assertEqual(len(self.asked), 2)
                self.assertIn(words, self.last(self.asked[1]))
                self.assertLess(time.monotonic() - began, 3)
                self.deliver.assert_not_called()  # the screen is new after a wait: look first

    async def test_the_model_is_not_told_to_give_only_one_command(self):
        self.goal = 3
        self.script = lambda m: 'click 100 100 "确定"\n' if self.page < 3 else 'done "完成"\n'
        await self.go()
        for messages in self.asked:
            self.assertNotIn('exactly one GUI command', str(messages))
            self.assertIn(voice.OUTPUT_RULE, str(messages[-1]))

    async def test_a_field_below_the_edge_is_brought_into_view(self):
        self.screen.items, self.screen.web = [Control('姓名', '', targets.EDIT, 100, 100)], True
        hidden = Control('税号', '', targets.EDIT, 100, 300)

        def reveal(root, name):
            if name == '税号':
                self.screen.items.append(hidden)
                return True
            return False
        self.screen.reveal = reveal
        plan = targets.plan_typing(self.screen, '12345678', '税号')
        self.assertEqual(plan.field, hidden)
        with self.assertRaises(targets.TargetError):
            targets.plan_typing(self.screen, '1', '没有的框')

    def drop_down(self, *entries, shows=None):
        box = Control('操作', '', targets.COMBO, 100, 100)
        self.screen.items, self.screen.web, self.chosen = [box], True, []

        def choose(root, field, name, *, only_look=False):
            hits = [entry for entry in entries if name in entry]
            if len(hits) != 1:
                raise targets.TargetError('Not chosen: its entries: ' + ', '.join(entries))
            if not only_look:
                self.chosen.append(hits[0])
            return shows or hits[0]
        self.screen.choose = choose
        self.goal = 1

    async def test_an_entry_of_a_drop_down_is_chosen_by_name(self):
        self.drop_down('技术部', '财务部')
        self.replies = ['type "技术部" into "操作"\n', 'done "完成"\n']
        self.assertEqual((await self.go())['status'], 'completed')
        self.assertEqual(self.chosen, ['技术部'])
        self.assertIn('now shows', self.last(self.asked[1]))
        self.deliver.assert_not_called()

    async def test_an_unknown_entry_changes_nothing_and_lists_the_entries(self):
        self.drop_down('技术部', '财务部')
        self.replies = ['type "人事部" into "操作"\n', 'done "没有这个部门"\n']
        await self.go()
        self.assertEqual(self.chosen, [])
        self.assertIn('财务部', self.last(self.asked[1]))

    async def test_a_risky_entry_needs_approval_by_its_full_name(self):
        for asked_for, allowed in (('删除', False), ('全部', False), ('全部', True)):
            with self.subTest(asked_for=asked_for, allowed=allowed):
                self.drop_down('归档', '删除全部邮件')
                self.replies = [f'type "{asked_for}" into "操作"\n', 'done "完成"\n']
                task = asyncio.create_task(self.go())
                await self.until(lambda: self.session.prompt or task.done())
                self.assertEqual((self.session.prompt or {}).get('reason'), 'delete')
                self.assertEqual(self.chosen, [])
                self.session._resolve(allowed)
                await asyncio.gather(task, return_exceptions=True)
                self.assertEqual(self.chosen, ['删除全部邮件'] if allowed else [])

    async def test_a_drop_down_that_does_not_take_the_entry_is_a_failure(self):
        self.drop_down('技术部', shows='请选择')
        self.replies = ['type "技术部" into "操作"\n', 'done "没有选上"\n']
        result = await self.go()
        self.assertFalse(result['steps'][0]['actions'][0]['ok'])

    async def test_after_the_page_was_scrolled_nothing_is_pressed_by_position_alone(self):
        self.goal = 1
        self.screen.items, self.screen.web = [Control('姓名', '', targets.EDIT, 100, 100)], True
        hidden = Control('税号', '', targets.EDIT, 100, 300)
        self.screen.reveal = lambda root, name: self.screen.items.append(hidden) or True
        self.session.unnamed.add(1)
        self.replies = ['type "12345678" into "税号"\nclick 700 500 "图标"\n', 'done "完成"\n']
        original = self.session.perform

        async def perform(*args, **kwargs):
            task = asyncio.create_task(original(*args, **kwargs))
            await asyncio.sleep(0)
            self.session.unnamed.add(1)  # this window was already found to have unnamed controls
            return await task
        with patch.object(self.session, 'perform', perform):
            await self.go()
        self.assertIsNone(self.session.prompt)
        pressed = [c.args[0].args['y'] for c in self.deliver.call_args_list if c.args[0].verb == 'click']
        self.assertEqual(len(pressed), 1)  # the field itself; its middle, give or take the rounding of the coordinates
        self.assertAlmostEqual(pressed[0], 300, delta=2)

    async def test_a_hidden_password_field_is_not_filled(self):
        self.goal = 1
        self.screen.items, self.screen.web = [Control('姓名', '', targets.EDIT, 100, 100)], True
        self.screen.reveal = lambda root, name: self.screen.items.append(Control('口令', '', targets.EDIT, 100,
                300)) or True
        self.screen.password = True
        self.replies = ['type "abc" into "口令"\n', 'done "请你自己填"\n']
        await self.go()
        self.assertNotIn('type', [c.args[0].verb for c in self.deliver.call_args_list])

    async def test_selected_text_is_replaced_without_another_click_into_the_field(self):
        """Naming the field used to click it again, which dropped the selection: the new text was added to the old one."""
        self.goal = 1
        self.screen.root, self.screen.web = 1, True
        self.screen.items = [Control('姓名', '', targets.EDIT, 100, 100), Control('电话', '', targets.EDIT, 100, 200)]
        for replies, clicks in ((['click 100 100 "姓名"\nhotkey ctrl+a\ntype "张三" into "姓名"\n'], 1),
                                (['click 100 100 "姓名"\nhotkey ctrl+a\n', 'type "张三" into "姓名"\n'], 1),
                                (['click 100 100 "姓名"\nhotkey ctrl+a\ntype "1" into "电话"\n'], 2),
                                (['click 100 100 "姓名"\nhotkey ctrl+a\ntype "张" into "姓名"\ntype "三" into "姓名"\n'], 2)):
            with self.subTest(replies=replies):
                self.deliver.reset_mock()
                self.replies = [*replies, 'done "完成"\n']
                await self.go()
                self.assertEqual([c.args[0].verb for c in self.deliver.call_args_list].count('click'), clicks)

    async def test_typing_stops_when_the_old_text_could_not_be_selected(self):
        self.goal = 1
        for picked, typed in ((False, 0), (True, 1), (None, 1)):
            with self.subTest(picked=picked):
                self.deliver.reset_mock(), self.asked.clear()
                self.screen.items, self.screen.root = [Control('姓名', '', targets.EDIT, 100, 100)], 1
                self.screen.select_all = lambda root: picked
                self.replies = ['click 100 100 "姓名"\nhotkey ctrl+a\ntype "张三"\n', 'done "完成"\n']
                await self.go()
                self.assertEqual([c.args[0].verb for c in self.deliver.call_args_list].count('type'), typed)
                self.assertEqual('was not selected' in self.last(self.asked[1]), picked is False)

    async def test_a_changed_request_keeps_the_notes(self):
        self.session.jotted, self.session.steering, self.goal = ['核对码 K1'], True, 1
        self.replies = ['done "完成"\n']
        await self.go()
        self.assertIn('核对码 K1', self.last(self.asked[-1]))

    async def test_unanswered_usage_question_waits_longer_than_a_risky_one(self):
        self.assertGreater(voice.USAGE_TIMEOUT, voice.CONFIRM_TIMEOUT)
        with patch.object(voice, 'CONFIRM_TIMEOUT', .02), patch.object(voice, 'USAGE_TIMEOUT', 5):
            self.session.settings = Settings(actionSpeed='fast', yieldToUser=False, usagePause=1)
            self.usage = {'prompt_tokens': 900, 'completion_tokens': 200}
            self.goal = 2
            self.script = lambda m: 'click 100 100 "确定"\n' if self.page < 2 else 'done "完成"\n'
            task = asyncio.create_task(self.go())
            await self.until(lambda: self.session.prompt)
            await asyncio.sleep(.1)
            self.assertIsNotNone(self.session.prompt)
            self.session._resolve(True)
            await self.until(lambda: self.session.prompt or task.done())
            self.session._resolve(True)
            self.assertEqual((await task)['status'], 'completed')


class HeartbeatTests(_Session):
    async def test_a_busy_bridge_does_not_end_a_task_but_a_lost_one_does(self):
        real = asyncio.get_running_loop().time
        skew = [0.0]
        for misses, away, survives in ((9, 60, True), (9, .05, False)):
            with self.subTest(misses=misses):
                self.goals.clear(), self.states.clear()
                calls = []

                async def check(http, cfg=None, limit=None):
                    calls.append(cfg)
                    if len(calls) in range(2, 2 + misses):
                        raise voice.Unavailable('bridge')
                with patch.object(voice, 'check_bridge', check), patch.object(voice, 'HEARTBEAT_S',
                        .02), patch.object(voice, 'BRIDGE_AWAY_S', away):
                    self.open(mic=False, first='很长的任务')
                    await self.until(lambda: self.goals)
                    await self.until(lambda: len(calls) > 4 or self.worker.done(), 9)
                    self.assertEqual(self.worker.done(), not survives)
                    self.assertEqual(self.engine.stop_current.await_count > 0, not survives)
                await self.finish()


for _case, _base in ((LongTaskTests, _Runtime), (HeartbeatTests, _Session)):
    for _name in [n for n in dir(_base) if n.startswith('test_')]:
        if _name not in vars(_case):
            setattr(_case, _name, None)  # shared set-up only
del _Runtime, _Session, _case, _base

if __name__ == '__main__':
    unittest.main()