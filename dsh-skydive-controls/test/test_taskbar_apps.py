import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from taskbar_apps import PinnedApp, TaskbarApps, spoken_key


class TaskbarAppsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for name in ('DSH NEXT', 'File Explorer', 'Microsoft Edge', 'Gemini', '微信'):
            (self.root / f'{name}.lnk').write_bytes(b'fake shortcut for enumeration')
        self.apps = TaskbarApps(self.root)

    def test_reads_only_lnk_files_and_normalizes_full_width_and_case(self):
        (self.root / 'not-a-shortcut.exe').write_bytes(b'x')
        (self.root / 'notes.txt').write_text('x', encoding='utf-8')
        entries = self.apps.refresh()
        self.assertEqual({e.name for e in entries}, {'DSH NEXT', 'File Explorer', 'Microsoft Edge', 'Gemini', '微信'})
        self.assertEqual(spoken_key(' ＤＳＨ　ＮＥＸＴ.lnk '), 'dshnext')
        for text, expected in [
            ('dsh', 'DSH NEXT'), ('DeepSeek Harness', 'DSH NEXT'), ('资源管理器', 'File Explorer'),
            ('浏览器', 'Microsoft Edge'), ('EDGE', 'Microsoft Edge'), ('谷歌Gemini', 'Gemini'),
            ('WeChat', '微信'), ('weixin', '微信'), ('微信', '微信'),
        ]:
            with self.subTest(text=text):
                self.assertEqual(self.apps.resolve(text).name, expected)
        self.assertIsNone(self.apps.resolve('Chrome'))
        self.assertIsNone(self.apps.resolve(''))

    def test_new_pin_is_discovered_after_refresh_and_launch_targets_the_original_lnk(self):
        self.assertIsNone(self.apps.resolve('钉钉'))
        (self.root / '钉钉.lnk').write_bytes(b'new pin')
        self.apps.refresh()
        entry = self.apps.resolve('钉钉')
        self.assertEqual(entry.name, '钉钉')
        self.assertTrue(entry.path.lower().endswith('.lnk'))
        with patch('os.startfile') as launch:
            self.apps.launch(entry)
        launch.assert_called_once_with(str((self.root / '钉钉.lnk').resolve()))

    def test_forged_entry_or_ambiguous_alias_is_never_launched(self):
        forged = PinnedApp('微信', str((self.root / 'moved.lnk').resolve()), frozenset({'微信'}))
        with patch('os.startfile') as launch:
            with self.assertRaises(ValueError):
                self.apps.launch(forged)
        launch.assert_not_called()
        (self.root / 'WeChat.lnk').write_bytes(b'another wechat pin')
        self.apps.refresh()
        self.assertIsNone(self.apps.resolve('WeChat'))
        self.assertIsNone(self.apps.resolve('微信'))
        self.assertIsNotNone(self.apps.resolve('Gemini'))

    def test_missing_folder_is_empty_and_bad_input_type_is_ignored(self):
        self.assertEqual(TaskbarApps(self.root / 'does-not-exist').entries, ())
        self.assertIsNone(self.apps.resolve(None))


if __name__ == '__main__':
    unittest.main()
