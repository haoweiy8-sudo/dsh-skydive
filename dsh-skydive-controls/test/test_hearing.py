"""What the speech model misheard is put right by its sound, and everything else stays."""
import own_home  # noqa: F401  (first: keeps the tests out of the real memory)
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import hearing
import voice


class NameTests(unittest.TestCase):
    def test_names_of_programs_and_sites(self):
        for heard, meant in (('打开exel。', '打开Excel。'), ('帮我打开oplook看看有没有新邮件', '帮我打开Outlook看看有没有新邮件'), ('打开powerpointin做一个汇报', '打开PowerPoint做一个汇报'),
                             ('在diHub上搜索DSH skyd。', '在GitHub上搜索DSH Skydive。'), ('打开 visualsual studio code。', '打开 Visual Studio Code。'), ('打开no升记一下', '打开Notion记一下'),
                             ('打开deepse的网站', '打开DeepSeek的网站'), ('用H打开百度', '用Edge打开百度'), ('打开H浏览器', '打开Edge浏览器'), ('打开到look', '打开Outlook'), ('打开stream', '打开Steam')):
            self.assertEqual(hearing.corrected(heard), meant)

    def test_right_sentences_stay(self):
        for said in ('打开notes文件夹', '把sales列求和', '搜索coffee', '打开report.xlsx', '打开Slack', '把VAT那列删掉', '打开team项目', '按H键', '用A列减去B列', '用H列算合计', '新建一个文件夹叫steem', '打开toCd',
                     '在B2输入onen', 'open the report folder', 'please sort the table by price', '搜索stream的意思', '换一个柱状图', '接一个电话', '点击Submit按钮', '切换到Sheet1', '打开Zotero',
                     '打开微软商店', '画像を保存して', '停下', '可以', '不要', '3月份的数据', '打开D盘', ''):
            self.assertEqual(hearing.corrected(said), said)

    def test_the_names_of_this_user_count_too(self):
        self.assertEqual(hearing.corrected('打开zoterro', ('Zotero',)), '打开Zotero')
        self.assertEqual(hearing.corrected('打开剪影专业板', ('剪映专业版',)), '打开剪映专业版')
        self.assertEqual(hearing.corrected('讨一下月豹。', (), ('月报',)), '跑一下月报。')
        self.assertEqual(hearing.corrected('讨一下月豹'), '讨一下月豹', 'no such flow')

    def test_words_that_sound_the_same(self):
        for heard, meant in (('打开Word解一份请假条', '打开Word写一份请假条'), ('新建一个文件夹教合同', '新建一个文件夹叫合同'), ('往下滚动一夜', '往下滚动一页'), ('打开威信', '打开微信')):
            self.assertEqual(hearing.corrected(heard), meant)

    def test_without_the_converter_of_windows_names_still_work(self):
        with patch.object(hearing, '_reader', return_value=None):
            hearing.syllable.cache_clear(), hearing._key.cache_clear(), hearing.names.cache_clear()
            self.assertEqual(hearing.corrected('打开oplook'), '打开Outlook')
            self.assertEqual(hearing.corrected('打开威信'), '打开威信')
        hearing.syllable.cache_clear(), hearing._key.cache_clear(), hearing.names.cache_clear()

    def test_another_language_is_noticed_and_kept_if_it_was_meant(self):
        for text, is_ in (('Zチ索 TH skyライ。', True), ('But AF left words.', True), ('open the window', False), ('打开Excel', False), ('OK', False)):
            self.assertEqual(hearing.foreign(text), is_, text)
        self.assertEqual(hearing.better('But AF left words.', '把PDF转成word。'), '把PDF转成word。')
        self.assertEqual(hearing.better('画像を保存して', '画像保存'), '画像を保存して' if not hearing._ORDER.match('画像保存') else '画像保存')
        self.assertEqual(hearing.better('コーヒーを飲みたい', '口喝想喝咖啡'), 'コーヒーを飲みたい')


class ListeningTests(unittest.IsolatedAsyncioTestCase):
    async def heard(self, text, again=''):
        class Ears:
            async def transcribe(self, pcm, rate): return SimpleNamespace(text=text)
        engine = SimpleNamespace(asr=Ears(), vad=SimpleNamespace(), _known_names=lambda: ((), ('月报',)))
        with patch.object(voice, 'in_chinese', return_value=again) as second, patch.object(voice, 'chinese_pc', return_value=True):
            return await voice.EarlyTranscript(engine).text(SimpleNamespace(pcm=b'')), second.call_count

    async def test_a_spoken_command_arrives_corrected(self):
        self.assertEqual(await self.heard('讨一下月豹'), ('跑一下月报', 0))
        self.assertEqual(await self.heard('But AF left words.', '把PDF转成word。'), ('把PDF转成Word。', 1))

    async def test_a_fault_leaves_what_was_heard(self):
        with patch.object(hearing, 'corrected', side_effect=RuntimeError):
            self.assertEqual((await self.heard('打开exel'))[0], '打开exel')


if __name__ == '__main__':
    unittest.main()
