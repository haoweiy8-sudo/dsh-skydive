"""Annotation rules, plus an opt-in real desktop check (SKYDIVE_GUI_TEST=1)."""
import os
import sys
import threading
import time
import unittest

from annotations import Note, NoteModel, color, hovered, note_from, reply_ttl
from skydive_agent.actions.parser import parse_action_line

GUI_ENABLED = os.environ.get('SKYDIVE_GUI_TEST') == '1' and sys.platform == 'win32'
double = lambda x, y: (x * 2, y * 2)


class NoteTests(unittest.TestCase):
    def note(self, line, group='g1', at=0.0):
        return note_from(parse_action_line(line), group, double, at, '#ffffff')

    def test_model_commands_become_physical_shapes(self):
        pen = self.note('pen 10 10 20 30 color=mint width=4')
        self.assertEqual((pen.kind, pen.points, pen.color, pen.width), ('pen', ((20, 20), (40, 60)), '#3fd9a4', 4))
        self.assertIsNone(pen.expires, 'a drawing stays until it is cleared')
        self.assertEqual(self.note('marker 1 1 5 5 ttl=2000').expires, 2.0)
        ring = self.note('ellipse 100 50 40 20 0 color=#ff0000 width=5')
        self.assertEqual((ring.kind, ring.color), ('pen', '#ff0000'))
        self.assertEqual(ring.points[0], ring.points[-1])
        label = self.note('label 30 40 "设置在这里" bg=off')
        self.assertEqual((label.points, label.text, label.bg), (((60, 80),), '设置在这里', False))
        self.assertEqual(self.note('say "你好"').kind, 'reply')
        self.assertEqual(self.note('caption "字幕"', at=5).expires, 12)
        with self.assertRaises(ValueError):
            note_from(parse_action_line('{"verb":"label","x":1,"y":1,"text":" "}'), 'g', double, 0, None)

    def test_colours_are_names_or_hex_only(self):
        self.assertEqual(color('Navy', None), '#1f3a68')
        self.assertEqual(color('#ABCDEF', None), '#abcdef')
        for bad in ('url(x)', '#fff', None, 'rgb(1,2,3)'):
            self.assertEqual(color(bad, 'keep'), 'keep')
        self.assertNotEqual(color('#010203', None), '#010203', 'the transparent key colour would be invisible')

    def test_groups_clear_separately_and_replies_replace_each_other(self):
        model = NoteModel()
        for group in ('a', 'b'):
            model.add(Note('pen', group, ((0, 0), (10, 10))))
        model.add(Note('reply', 'reply', text='一'))
        model.add(Note('reply', 'reply', text='二'))
        self.assertEqual([n.text for n in model.items if n.kind == 'reply'], ['二'])
        self.assertTrue(model.clear('a'))
        self.assertEqual({n.group for n in model.items}, {'b', 'reply'})
        self.assertFalse(model.clear('a'))
        self.assertTrue(model.clear())
        self.assertFalse(model.items)

    def test_expiry_and_size_limit(self):
        model = NoteModel()
        model.add(Note('caption', 'caption', text='x', expires=5))
        self.assertFalse(model.expire(4))
        self.assertTrue(model.expire(5))
        for n in range(500):
            model.add(Note('pen', str(n), ((0, 0), (1, 1))))
        self.assertEqual(len(model.items), 240)
        self.assertLess(reply_ttl('短'), reply_ttl('长' * 200))
        self.assertLessEqual(reply_ttl('长' * 9000), 45)

    def test_hover_picks_the_smallest_drawing_under_the_pointer(self):
        model = NoteModel()
        model.add(Note('pen', 'big', ((0, 0), (800, 600))))
        model.add(Note('pen', 'small', ((100, 100), (140, 140))))
        boxes = model.boxes()
        self.assertEqual(hovered(boxes, 120, 120), 'small')
        self.assertEqual(hovered(boxes, 600, 400), 'big')
        self.assertIsNone(hovered(boxes, 2000, 2000))


@unittest.skipUnless(GUI_ENABLED, 'set SKYDIVE_GUI_TEST=1 for the real-desktop annotation smoke')
class NoteOverlayGuiTests(unittest.TestCase):
    """Shows a small drawing for about two seconds. Sends no input to any window."""

    def setUp(self):
        import ctypes
        import tkinter as tk
        from ctypes import wintypes
        aware = ctypes.windll.user32.SetProcessDpiAwarenessContext
        aware.argtypes = (ctypes.c_void_p,)
        aware(ctypes.c_void_p(-4))
        self.user32 = ctypes.windll.user32
        self.user32.GetForegroundWindow.restype = wintypes.HWND
        self.user32.SetForegroundWindow.argtypes = (wintypes.HWND,)
        before = self.user32.GetForegroundWindow()
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.update()
        self.addCleanup(self.root.destroy)
        self.user32.SetForegroundWindow(before)

    def pump(self, overlay, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.root.update()
            if overlay.failure:
                raise overlay.failure
            time.sleep(0.005)

    def pixels(self, wanted):
        from PIL import ImageGrab
        raw = ImageGrab.grab(bbox=(300, 200, 800, 420)).convert('RGB').tobytes()
        return sum(raw[i:i + 3] == wanted for i in range(0, len(raw), 3))

    def draw(self, overlay):
        overlay.begin()
        point = lambda x, y: (x, y)
        for line in ('pen 330 230 700 230 color=#fe01fd width=8', 'marker 330 330 700 330 color=#fe01fd width=20',
                     'label 330 250 "标注测试"'):
            self.assertTrue(overlay.show(parse_action_line(line), point))
        overlay.say('屏幕回复测试')

    def test_visible_to_the_user_but_absent_from_screenshots(self):
        from annotations import NoteOverlay
        from unittest.mock import patch
        foreground = self.user32.GetForegroundWindow()
        key = bytes((0xfe, 0x01, 0xfd))
        with patch.dict(os.environ, DSH_SKYDIVE_CAPTURABLE='1'):
            seen = NoteOverlay(self.root)
            self.draw(seen)
            self.pump(seen, 0.5)
            self.assertGreater(self.pixels(key), 1500, 'the drawing was not painted')
            self.assertFalse(seen.excluded)
            seen.clear()
            self.pump(seen, 0.2)
            self.assertEqual(self.pixels(key), 0)
        hidden = NoteOverlay(self.root)
        self.draw(hidden)
        hidden.doing('点击「保存」')
        self.pump(hidden, 0.5)
        self.assertTrue(hidden.bubble.sprite.shown)
        self.assertIn('reply', hidden._painted)
        self.assertTrue(hidden.excluded)
        self.assertTrue(all(entry['shown'] for entry in hidden._windows.values()))
        self.assertEqual(self.pixels(key), 0, 'the drawing leaked into a screenshot')
        self.assertEqual(self.user32.GetForegroundWindow(), foreground, 'the overlay took the focus')
        hidden.clear()
        self.pump(hidden, 0.2)
        self.assertFalse(any(entry['shown'] for entry in hidden._windows.values()))
        self.assertEqual(hidden.bubble.want[0], '点击「保存」', 'the running step comes back')
        hidden.doing('')
        self.pump(hidden, 0.5)
        self.assertFalse(hidden.bubble.sprite.shown)


@unittest.skipUnless(GUI_ENABLED, 'set SKYDIVE_GUI_TEST=1 for the real-desktop check')
class VeilTests(unittest.TestCase):
    def test_a_button_under_the_bar_is_found_instead_of_the_bar(self):
        """A message box of another program, with a window of ours right over its button. Nothing is pressed."""
        import ctypes
        import subprocess
        import tkinter as tk
        from ctypes import wintypes
        import guard
        import targets
        from annotations import toplevel_handle
        from layered import Veil
        user = ctypes.windll.user32
        user.FindWindowW.restype = wintypes.HWND
        user.FindWindowExW.restype = wintypes.HWND
        user.FindWindowExW.argtypes = (wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR)
        user.GetWindowRect.argtypes = (wintypes.HWND, ctypes.c_void_p)
        other = subprocess.Popen([sys.executable, '-c',
                                  "import ctypes; ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4));"
                                  "ctypes.windll.user32.MessageBoxW(0, 'Veil', 'SkydiveVeilTest', 0x40000)"])

        def desktop_is_back():
            """Windows has no window in front for a moment after the box is gone, which upsets the next test."""
            until = time.monotonic() + 3
            while not user.GetForegroundWindow() and time.monotonic() < until:
                time.sleep(.05)
        self.addCleanup(desktop_is_back)
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        until, box = time.monotonic() + 8, None
        while not box and time.monotonic() < until:
            time.sleep(.1)
            box = user.FindWindowW(None, 'SkydiveVeilTest')
        time.sleep(.3)
        spot = wintypes.RECT()
        user.GetWindowRect(user.FindWindowExW(box, None, 'Button', None), ctypes.byref(spot))
        x, y = (spot.left + spot.right) // 2, (spot.top + spot.bottom) // 2
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.overrideredirect(True)
        root.attributes('-topmost', True)
        root.attributes('-alpha', .996)
        root.geometry(f'300x60+{x - 150}+{y - 30}')
        root.update()
        screen = targets.Screen()
        found = []

        def look():
            found.append(screen.at(x, y).name)
        def ask():
            thread = threading.Thread(target=look)  # as in a task: not on the thread of the window
            thread.start()
            while thread.is_alive():
                root.update()
                time.sleep(.005)
        ask()
        hwnd = toplevel_handle(root)
        self.addCleanup(setattr, guard, 'aside', guard.aside)
        guard.aside = Veil(hwnd)
        ask()
        self.assertEqual(found[0], '', 'the bar did not cover the button, so this test proves nothing')
        # its name depends on the language of Windows
        self.assertTrue(found[1], 'the button under the bar was not found')
        user.GetWindowLongW.argtypes = (wintypes.HWND, ctypes.c_int)
        self.assertFalse(user.GetWindowLongW(hwnd, -20) & 0x20, 'the bar no longer takes clicks')


if __name__ == '__main__':
    unittest.main()
