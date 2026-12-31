"""The user's prompt handbook: complete, found by the right requests, and silent for the others."""
import own_home  # noqa: F401  (first: keeps the tests out of the real memory)
import json
from pathlib import Path
import unittest

import prompt_book
from settings import Settings
import voice
import work


class HandbookTests(unittest.TestCase):
    def test_all_165_templates_are_there(self):
        data = json.loads(prompt_book.BOOK.read_text('utf-8'))
        self.assertEqual(len({t['id'] for t in data['templates']}), 165)
        self.assertTrue(all(t['title'] and len(t['text']) >= 15 for t in data['templates']))
        self.assertEqual(sorted(data['notes']), ['13', '14', '15'])

    def test_a_request_finds_its_template(self):
        for request, wanted in {'帮我写封邮件给老板请假': '4-01', '让 ChatGPT 帮我润色这段话': '3-06', '打开 DeepSeek 帮我改简历': '5-03',
                                '去小红书写一篇咖啡店笔记': '10-05', '把这份会议记录整理成纪要': '4-05', '翻译成日语': '8-01',
                                '写一个 Python 脚本批量重命名': '9-02', '帮我准备面试自我介绍': '5-07', '制定一个三个月的学习计划': '6-01',
                                '打开即梦生成一个产品展示视频': '14-02', '用 suno 写一首国风歌曲': '15-02', '帮我画一张春节海报': '13-07',
                                '让 Kimi 解释一下量子力学': '2-01'}.items():
            with self.subTest(request=request):
                self.assertEqual(prompt_book.pick(request)[0][0]['id'], wanted)

    def test_ordinary_tasks_carry_no_template(self):
        for request in ('打开微信', '给张三发消息说我晚点到', '把下载里的图片按月份整理好', '点一下保存', '打开计算器算 12+7', '把日期改成下周三',
                        '移动鼠标给我看看', '关掉浏览器', '继续', '', '往下翻一点', '你的鼠标在哪里呢？'):
            with self.subTest(request=request):
                self.assertEqual(prompt_book.advice(request), '')

    def test_pictures_get_the_formula_and_the_text_stays_short(self):
        self.assertIn('主体 + 动作或状态 + 环境', prompt_book.advice('用豆包画一只猫'))
        for request in ('用即梦画一张水彩风景海报', '写一封商务邮件翻译成英语', '生成一个 8 秒的美食视频'):
            self.assertLess(len(prompt_book.advice(request)), 2900)

    def test_the_switch_turns_it_off_and_a_missing_file_does_no_harm(self):
        request = '帮我写封邮件给老板请假'
        on, off = (voice.session_prompt(Settings(promptBook=value), '', request) for value in (True, False))
        self.assertIn('写工作邮件', on)
        self.assertIn('"verb":"brief"', on)
        self.assertEqual(off, voice.WINDOWS_RULES + '\n\n' + work.advice(request))
        old = prompt_book.BOOK
        try:
            prompt_book.BOOK = Path('missing.json')
            prompt_book.book.cache_clear()
            self.assertEqual(prompt_book.advice(request), '')
        finally:
            prompt_book.BOOK = old
            prompt_book.book.cache_clear()


if __name__ == '__main__':
    unittest.main()
