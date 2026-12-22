import unittest
from handoff import parse_handoff


class SpeechRouting(unittest.TestCase):
    def test_explicit_only(self):
        for phrase, mode, target, text in [
            ('在 DSH 输入：发给 Claude：你好', 'draft', 'dsh', '发给 Claude：你好'),
            ('发给 D S H：检查这个项目。', 'send', 'dsh', '检查这个项目。'),
            ('请发给你自己，列出测试项', 'send', 'dsh', '列出测试项'),
            ('在当前会话输入 做个表', 'draft', 'dsh', '做个表'),
            ('发给当前 AI：请列计划', 'send', 'current', '请列计划'),
            ('在 Chat GPT 输入：你好！', 'draft', 'chatgpt', '你好！'),
            ('发给 Claude：Test A:B', 'send', 'claude', 'Test A:B'),
            ('send to Gemini: test!', 'send', 'gemini', 'test!'),
            ('type in Copilot: test', 'draft', 'copilot', 'test'),
            ('发给DeepSeek帮我检查', 'send', 'deepseek', '帮我检查')]:
            with self.subTest(phrase=phrase):
                result = parse_handoff(phrase)
                self.assertEqual((result.mode, result.target, result.text), (mode, target, text))

    def test_reject_does_not_route_to_vision(self):
        for phrase in ['不要发给 DSH：你好', '发给 DSH', '发给 Claude：。', '发给 DSH：a\nb',
                       '发给 DSH：/clear', '发给 DSH：／exit', '发给 不知道：你好', '在 ChatGPT 输入',
                       '不要在DSH输入：hello', '发给 DSHother：abc', '给 Claude 发送 abc',
                       'send to Claude', 'do not send to DSH: hi', '发给你自己：x\txyz', '发给 DSH：\u200b/reset',
                       '发给 DSH：' + 'a' * 2001, '发给 DSH 和 ChatGPT：你好', '把任务交给 ChatGPT']:
            with self.subTest(phrase=phrase):
                self.assertEqual(parse_handoff(phrase).mode, 'reject')

    def test_question_correction_or_alternative_is_not_send_consent(self):
        for phrase in ['发给 DSH 吗？', '发给 DSH 还是 Claude？', '发给 DSH，算了别发',
                       '发给 DSH 帮我检查，等等先别发', 'send to Claude or DSH: hello',
                       'send to DSH, actually do not send it', '发给 DSH 对吗', '发给 DSH 以及 Claude']:
            with self.subTest(phrase=phrase):
                self.assertEqual(parse_handoff(phrase).mode, 'reject')
        for body in ['还是 Claude？', '算了别发', '和 ChatGPT：你好', '问题：明天会下雨吗？']:
            self.assertEqual(parse_handoff('发给 DSH：'+body).text, body)

    def test_original_tasks_unaffected(self):
        for phrase in ['打开计算器', '打开 ChatGPT', '在记事本输入你好', '点击右上角', '向下滚动']:
            self.assertIsNone(parse_handoff(phrase))
