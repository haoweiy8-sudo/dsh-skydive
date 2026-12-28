import own_home  # noqa: F401  (first: keeps the tests out of the real memory)
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import settings
from settings import FORGET, REMEMBER, Memory, Settings, changed, clean, parse_hotkey


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, DSH_SKYDIVE_HOME=str(self.folder)))

    def test_missing_or_broken_file_gives_defaults(self):
        self.assertEqual(settings.load_settings(), Settings())
        (self.folder / 'settings.json').write_text('{broken', 'utf-8')
        self.assertEqual(settings.load_settings(), Settings())
        self.assertEqual(Settings().model, 'deepseek-flash')
        self.assertTrue(Settings().confirm)

    def test_round_trip_and_no_temporary_files_left(self):
        value = changed(Settings(), model='my-provider/vision-1', instructions='用中文\n简短回答', actionSpeed='fast')
        settings.save_settings(value)
        self.assertEqual(settings.load_settings(), value)
        self.assertEqual([p.name for p in self.folder.iterdir()], ['settings.json'])

    def test_invalid_fields_fall_back_one_by_one(self):
        value = clean({'model': 'bad name\n', 'actionSpeed': 'warp', 'memory': 'yes', 'usagePause': True,
                       'modelSpeed': 'standard', 'noteBg': 'red', 'unknown': 1})
        self.assertEqual(value, Settings(modelSpeed='standard'))
        self.assertEqual(clean([1]), Settings())
        for field, bad in {'model': '', 'hotkey': 'a', 'usagePause': -1, 'instructions': 'x' * 2001}.items():
            with self.assertRaisesRegex(ValueError, field):
                changed(Settings(), **{field: bad})

    def test_speeds_really_differ(self):
        slow, middle, fast = (Settings(actionSpeed=s) for s in settings.ACTION_SPEEDS)
        self.assertGreater(slow.pace, middle.pace)
        self.assertGreater(middle.pace, fast.pace)
        self.assertGreater(slow.settle_ms, fast.settle_ms)

    def test_hotkeys(self):
        self.assertEqual(parse_hotkey('ctrl+alt+space'), (3, 0x20))
        self.assertEqual(parse_hotkey(' Ctrl + Shift + F9 '), (6, 0x78))
        self.assertEqual(parse_hotkey('win+k'), (8, 0x4B))
        self.assertIsNone(parse_hotkey(''))
        for bad in ('space', 'shift+a', 'ctrl+ctrl+a', 'ctrl+', 'ctrl+f25', 'hyper+a', 'ctrl+ab'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_hotkey(bad)


class MemoryTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'memory.json'
        self.memory = Memory(self.path)

    def test_facts_and_tasks_are_bounded_text(self):
        self.assertEqual(self.memory.digest(), '')
        for n in range(40):
            self.memory.record(f'任务{n}\n第二行', '完成')
            self.memory.remember(f'事实{n}')
        self.memory.remember('事实39')
        raw = json.loads(self.path.read_text('utf-8'))
        self.assertEqual((len(raw['facts']), len(raw['tasks'])), (30, 20))
        self.assertEqual(raw['tasks'][-1]['goal'], '任务39 第二行')
        self.assertEqual(raw['facts'].count('事实39'), 1)
        digest = self.memory.digest()
        self.assertIn('事实39', digest)
        self.assertIn('任务39', digest)
        self.assertNotIn('任务20', digest)

    def test_reset_removes_the_file_and_is_repeatable(self):
        self.memory.remember('x' * 5)
        self.memory.reset()
        self.assertFalse(self.path.exists())
        self.memory.reset()
        self.assertEqual(self.memory.digest(), '')

    def test_corrupt_memory_is_ignored(self):
        self.path.write_text('{"facts": 3, "tasks": [1, {"goal": 2}]}', 'utf-8')
        self.assertEqual(self.memory.digest(), '')

    def test_spoken_memory_phrases(self):
        self.assertEqual(REMEMBER.match('记住：我的作品集在 D 盘')['fact'], '我的作品集在 D 盘')
        self.assertEqual(REMEMBER.match('请记一下我喜欢简短回答')['fact'], '我喜欢简短回答')
        self.assertEqual(REMEMBER.match('Remember that I use Edge')['fact'], 'I use Edge')
        self.assertIsNone(REMEMBER.match('打开记事本'))
        for phrase in ('重置记忆', '清空你的记忆。', '忘掉所有', 'Reset memory', 'please clear your memory'):
            self.assertTrue(FORGET.match(phrase), phrase)
        for phrase in ('忘掉刚才那句', '清空回收站', '重置路由器'):
            self.assertFalse(FORGET.match(phrase), phrase)


class PlaceTests(unittest.TestCase):
    def test_the_bar_remembers_its_place_and_ignores_nonsense(self):
        import os
        import tempfile
        from unittest.mock import patch
        import settings
        with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, DSH_SKYDIVE_HOME=home):
            self.assertEqual(settings.load_place(), {'intro': False})
            settings.save_place(middle=700, top=12)
            settings.save_place(intro=True)
            self.assertEqual(settings.load_place(), {'middle': 700, 'top': 12, 'intro': True})
            (settings.home() / 'bar.json').write_text('{"middle": "x", "top": -5, "intro": 1}', 'utf-8')
            self.assertEqual(settings.load_place(), {'intro': False})
            self.assertFalse((settings.home() / 'settings.json').exists(),
                             'moving the bar must not freeze the default settings')


class OwnHomeTests(unittest.TestCase):
    def test_no_test_can_write_into_the_real_memory(self):
        import re
        uses = re.compile(r'^\s*"?(?:import (?:voice|bar|settings)\b|from (?:voice|bar|settings|bar_view|settings_window) import)', re.M)
        for file in Path(__file__).parent.glob('test_*.py'):
            text = file.read_text('utf-8')
            if uses.search(text):
                self.assertRegex(text, r'(?m)^import own_home\b', file.name)
                self.assertLess(text.index('import own_home'), uses.search(text).start(), file.name)


if __name__ == '__main__':
    unittest.main()
