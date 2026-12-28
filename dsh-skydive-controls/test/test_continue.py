"""Going on by itself: waiting tasks, a model service that is away, "go on", the limit, and closing itself."""
import own_home  # noqa: F401  (first: keeps the tests out of the real memory)
import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from bar import BarState
from layered import head_mask, pointer_picture
import phrases
from settings import Settings
from test_session import SessionBase
import voice


class PhraseTests(unittest.TestCase):
    def test_close_yourself_is_not_close_something_else(self):
        for text in ('关闭自己', '把你自己关掉。', '你自己把你自己关掉。', '现在把自己关了', '关掉 Skydive', '退出', '把浮条关了', 'close yourself',
                     '啊，你自己把你自己关掉。', '你把你自己关掉很难吗？', '你能不能把自己关了', '好的，退出吧', '哥，你把自己给关了行不行'):
            self.assertTrue(phrases.is_close(text), text)
        for text in ('关闭', '关闭计算器', '关掉记事本', '退出登录', '退出全屏', '关掉这个窗口', '先不关', '不要关掉自己', '为什么关不掉自己', '把自己的窗口关掉'):
            self.assertFalse(phrases.is_close(text), text)

    def test_the_wish_at_the_end_is_taken_off(self):
        for text, rest in {'算一下1+1，然后关闭自己': '算一下1+1', '写完报告后关掉你自己': '写完报告', '做完后关闭自己': '',
                           '整理 A 盘。全部算完以后，把浮条关掉': '整理 A 盘', '写完后关闭记事本': None,
                           '打开记事本然后关掉它': None}.items():
            self.assertEqual(phrases.close_after(text), rest, text)

    def test_what_waits_and_what_changes_the_running_task(self):
        for text, rest in {'然后把结果记下来': '把结果记下来', '做完后再打开计算器': '打开计算器', '接下来，整理图片': '整理图片',
                           '接着做吧': None, '继续': None, '再把日期改成下周三': None, '只要图片': None, '然后': None}.items():
            self.assertEqual(phrases.later(text), rest, text)
        self.assertTrue(phrases.is_continue('继续刚才的任务') and phrases.is_continue('接着做'))
        self.assertFalse(phrases.is_continue('继续往下滚动'))


class GoOnTests(SessionBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.enterContext(patch.object(voice, 'RESUME_WAITS_S', (.01, .01, .01)))
        self.awake = self.enterContext(patch.object(voice, 'stay_awake', Mock()))

    def answers(self, *results):
        """The engine gives these results one after another. A callable may act on the session first."""
        left = list(results)

        async def submit(goal, *, source, wait):
            self.goals.append((goal, source))
            result = left.pop(0) if left else {'status': 'completed'}
            return result() if callable(result) else result
        self.engine.submit_text = submit

    def away(self):
        self.session.trouble = True
        return {'status': 'error', 'error': 'HTTP 503'}

    async def test_a_waiting_task_starts_by_itself_and_keeps_the_notes(self):
        self.open(mic=False, first='抄下总额')
        await self.until(lambda: self.goals)
        self.session.note('总额 2374')
        self.session.tokens = 700
        self.assertTrue(self.session.submit('然后把它填进表格'))
        await self.until(lambda: self.session.queue)
        self.assertEqual(len(self.goals), 1, 'the running task goes on')
        self.release.set()
        self.assertIsNone(await asyncio.wait_for(self.worker, 2))
        self.assertEqual([goal for goal, _ in self.goals], ['抄下总额', '把它填进表格'])
        self.assertEqual((self.session.jotted, self.session.tokens), (['总额 2374'], 700))
        self.assertEqual(self.states, ['working', 'working', 'listening', 'stopping'])
        self.assertEqual([call.args for call in self.awake.call_args_list], [(True,), (False,)])

    async def test_stopping_also_drops_what_waits(self):
        self.open()
        await self.until(lambda: self.states == ['listening'])
        self.say('整理桌面文件')
        await self.until(lambda: self.goals)
        self.session.submit('然后整理图片'), self.session.submit('做完后关闭自己')
        await self.until(lambda: self.session.queue and self.session.leave_after)
        self.session.stop_task()
        await self.until(lambda: self.states[-1] == 'listening')
        self.assertEqual((len(self.session.queue), self.session.leave_after, self.session.leave, len(self.goals)),
                         (0, False, None, 1))

    async def test_a_failed_task_does_not_start_the_next_one(self):
        self.answers(lambda: self.session.queue.append('第二件') or {'status': 'max_steps'})
        self.open(mic=False, first='第一件；做完后关闭自己')
        await asyncio.wait_for(self.worker, 2)
        self.assertEqual(len(self.goals), 1)
        self.assertIn('1 件没有开始', self.notices[0]['text'])
        self.assertIsNone(self.session.leave, 'the reason must stay readable')

    async def test_goes_on_after_the_model_service_was_away(self):
        self.answers(self.away, self.away, {'status': 'completed'})
        self.open(mic=False, first='整理桌面文件')
        self.assertIsNone(await asyncio.wait_for(self.worker, 2))
        self.assertEqual(len(self.goals), 3)
        self.assertIn('Task: 整理桌面文件', self.goals[2][0])
        self.assertIn('do not repeat finished steps', self.goals[2][0])
        self.assertFalse(self.notices)

    async def test_gives_up_when_the_service_stays_away_or_the_account_is_empty(self):
        for results, tries in (([self.away] * 9, 4), ([{'status': 'error', 'error': 'INSUFFICIENT_BALANCE'}], 1)):
            self.goals.clear(), self.states.clear(), self.notices.clear()
            self.answers(*results)
            self.open(mic=False, first='整理桌面文件')
            self.assertEqual(await asyncio.wait_for(self.worker, 2), 'failed')
            self.assertEqual((len(self.goals), len(self.notices)), (tries, 1))

    async def test_a_reviewer_that_gives_up_is_asked_for_other_ways(self):
        def acted():
            self.session.acted_at += 1
            return {'status': 'paused'}
        def broke():
            self.session.acted_at += 1
            return {'status': 'error', 'error': 'a step broke off'}

        def further():
            self.session.turns += 40
            return acted()
        for results, tries in (([acted] * 9, 4), ([{'status': 'paused'}] * 5, 1),
                               ([broke, broke, {'status': 'paused'}], 3),
                               ([further] * 20, 11)):  # it always ends: ten other ways for one task at most
            self.goals.clear(), self.notices.clear()
            self.answers(*results)
            self.open(mic=False, first='整理桌面文件')
            await asyncio.wait_for(self.worker, 2)
            self.assertEqual((len(self.goals), len(self.notices)), (tries, 1))

    async def test_go_on_takes_up_a_stopped_task_with_its_notes(self):
        self.open()
        await self.until(lambda: self.states == ['listening'])
        self.say('整理桌面文件')
        await self.until(lambda: self.goals)
        self.session.note('已完成 A 到 F')
        self.session.set_brief('目标：按字母分类')
        self.session.stop_task()
        await self.until(lambda: self.states[-1] == 'listening')
        self.say('继续。')
        await self.until(lambda: len(self.goals) == 2)
        self.assertIn('Task: 整理桌面文件', self.goals[1][0])
        self.assertEqual((self.session.jotted, self.session.brief), (['已完成 A 到 F'], '目标：按字母分类'))
        self.release.set()
        await self.until(lambda: self.states[-1] == 'listening')
        self.assertIsNone(self.engine._unfinished)

    async def test_go_on_also_works_after_the_bar_was_closed(self):
        self.open(mic=False, first='整理桌面文件')
        await self.until(lambda: self.goals)
        self.session.set_brief('目标：按月份分类；完成标准：桌面没有散文件')
        self.session.note('1 到 40 个', 'progress'), self.session.note('1 到 80 个',
                'progress'), self.session.note('发票在 D 盘')
        self.session.stop()
        await asyncio.wait_for(self.worker, 2)
        self.engine._unfinished = None  # a new process knows nothing
        self.goals.clear()
        self.open(mic=False, first='继续')
        await self.until(lambda: self.goals)
        self.assertIn('Task: 整理桌面文件', self.goals[0][0])
        self.assertEqual(self.session.jotted, ['[progress] 1 到 80 个', '发票在 D 盘'])
        self.assertIn('没有散文件', self.session.notes_line())
        self.assertIsNotNone(self.memory.last_task())
        self.release.set()
        await asyncio.wait_for(self.worker, 2)
        self.assertIsNone(self.memory.last_task(), 'a finished task leaves nothing behind')

    async def test_nothing_is_kept_on_disk_without_memory(self):
        self.open(mic=False, first='整理桌面文件')
        self.session.settings = Settings(actionSpeed='fast', yieldToUser=False, memory=False)  # before it starts to run
        await self.until(lambda: self.goals)
        self.session.note('秘密')
        self.assertFalse(self.memory.task_path.exists())

    async def test_closes_itself_only_after_success_and_words_stop_the_countdown(self):
        self.open()
        await self.until(lambda: self.states == ['listening'])
        self.release.set()
        self.say('整理桌面文件，然后关闭自己')
        await self.until(lambda: self.session.leave == 'done')
        self.assertEqual(self.goals[0][0], '整理桌面文件')
        self.say('先不关')
        await self.until(lambda: self.session.leave is None)
        self.assertEqual(len(self.goals), 1)
        self.session.settings = Settings(actionSpeed='fast', yieldToUser=False, autoClose=True)
        self.say('整理图片')
        await self.until(lambda: self.session.leave == 'done')
        self.say('好的')
        await self.until(lambda: self.session.leave == 'now')

    def test_the_limit_is_two_hundred_million_tokens(self):
        self.assertEqual((Settings().usagePause * 1000, voice.amount(200_000_000), voice.amount(2_000_000),
                          voice.amount(8400)),
                         (200_000_000, '2 亿', '200 万', '8.4 千'))
        self.assertFalse(Settings().autoClose)


class LeavingTests(unittest.TestCase):
    def setUp(self):
        self.now, self.states = 10.0, []
        self.enterContext(patch('bar.time.monotonic', side_effect=lambda: self.now))

        def factory(report, **_):
            self.report = report
            self.session = SimpleNamespace(leave=None, said=False, start=lambda: None,
                                           stop=lambda: self.report('paused'), submit=Mock())
            return self.session
        self.bar = BarState(factory, lambda state, error: self.states.append(state))

    def finished(self):
        self.bar.send('整理图片')
        self.report('working')
        self.session.leave = 'done'
        self.report('paused')

    def test_counts_down_and_closes(self):
        self.finished()
        self.assertEqual(self.bar.leaving(), 8)
        self.now += 7.5
        self.assertEqual((self.bar.leaving(), self.bar.state), (1, 'paused'))
        self.now += 1
        self.assertIsNone(self.bar.leaving())
        self.assertEqual(self.bar.state, 'closed')

    def test_typing_the_button_or_a_new_task_keeps_it_open(self):
        for keep in (lambda: self.bar.leaving(typing=True), self.bar.stay, lambda: self.bar.send('再来一件')):
            self.finished()
            self.assertEqual(self.bar.leaving(), 8)
            keep()
            self.now += 60
            self.assertIsNone(self.bar.leaving())
            self.assertNotEqual(self.bar.state, 'closed')
            self.report('paused') if self.bar.session else None
            self.now += 5

    def test_close_yourself_works_with_and_without_a_task(self):
        self.bar.send('整理图片')
        self.report('working')
        self.assertTrue(self.bar.send('关闭自己'))
        self.session.submit.assert_not_called()
        self.assertEqual(self.bar.state, 'closed')
        self.setUp()
        self.assertTrue(self.bar.send('把你自己关掉'))
        self.assertEqual(self.states, ['closed'])


class PointerTests(unittest.TestCase):
    def test_the_tip_of_the_picture_is_the_place_that_is_clicked(self):
        for scale in (1.0, 1.25, 2.0):
            for zoom in (1.0, .87):
                picture, x, y = pointer_picture(scale, zoom)
                solid = picture.getchannel('A').point(lambda v: 255 if v > 200 else 0).getbbox()
                self.assertLessEqual(max(abs(solid[0] - x), abs(solid[1] - y)), 3 * scale, (scale, zoom))
                self.assertLess(max(solid[2], solid[3]), min(picture.size), 'nothing is cut off')
        self.assertEqual(head_mask((60, 60), 2).getbbox() is None, False)


if __name__ == '__main__':
    unittest.main()
