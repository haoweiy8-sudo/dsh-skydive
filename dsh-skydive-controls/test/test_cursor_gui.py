"""Opt-in real desktop smoke for the transparent cursor window.

Run with ``SKYDIVE_GUI_TEST=1`` on an unlocked Windows desktop. It never sends
input and does not touch another application's window. It briefly shows a
click-through pointer, reads back the desktop pixels and hides it again.
"""
import ctypes
import os
from pathlib import Path
import sys
import time
import unittest

from cursor_overlay import CursorOverlay, TRAIL_BRIGHT


GUI_ENABLED = os.environ.get('SKYDIVE_GUI_TEST') == '1' and sys.platform == 'win32'


@unittest.skipUnless(GUI_ENABLED, 'set SKYDIVE_GUI_TEST=1 for the real-desktop cursor smoke')
class CursorOverlayGuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from ctypes import wintypes
        from PIL import Image, ImageGrab
        cls.Image = Image
        cls.ImageGrab = ImageGrab
        try:
            aware = ctypes.windll.user32.SetProcessDpiAwarenessContext
            aware.argtypes = (ctypes.c_void_p,)
            aware.restype = ctypes.c_bool
            aware(ctypes.c_void_p(-4))
        except (AttributeError, OSError):
            pass
        user32 = ctypes.windll.user32
        get = user32.GetWindowLongPtrW
        get.argtypes = (wintypes.HWND, ctypes.c_int)
        get.restype = ctypes.c_ssize_t
        cls.get_style = staticmethod(get)
        cls.POINT = wintypes.POINT
        cls.WindowFromPoint = user32.WindowFromPoint
        cls.WindowFromPoint.argtypes = (wintypes.POINT,)
        cls.WindowFromPoint.restype = wintypes.HWND
        cls.IsWindowVisible = user32.IsWindowVisible
        cls.IsWindowVisible.argtypes = (wintypes.HWND,)
        cls.IsWindowVisible.restype = wintypes.BOOL
        cls.GetForegroundWindow = user32.GetForegroundWindow
        cls.GetForegroundWindow.restype = wintypes.HWND
        cls.SetForegroundWindow = user32.SetForegroundWindow
        cls.SetForegroundWindow.argtypes = (wintypes.HWND,)
        cls.SetForegroundWindow.restype = wintypes.BOOL

    def setUp(self):
        import tkinter as tk
        end = time.monotonic() + 3  # Windows has none for a moment after the window of the test before is gone
        while not self.GetForegroundWindow() and time.monotonic() < end:
            time.sleep(.02)
        self.foreground_before = self.GetForegroundWindow()
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.update()
        # The real bar owns a long-lived root. This standalone smoke creates
        # one only for the test, so hand its initial focus back first.
        end = time.monotonic() + 3  # Windows may refuse the first tries
        while self.GetForegroundWindow() != self.foreground_before and time.monotonic() < end:
            ctypes.windll.user32.keybd_event(0xFC, 0, 0, 0), ctypes.windll.user32.keybd_event(0xFC, 0, 2, 0)
            self.SetForegroundWindow(self.foreground_before)
            time.sleep(.02)
        self.assertEqual(self.GetForegroundWindow(), self.foreground_before)
        self.addCleanup(self._destroy)
        self.overlay = CursorOverlay(self.root)
        self.root.update()
        self.assertEqual(self.GetForegroundWindow(), self.foreground_before)

    def _destroy(self):
        try:
            self.root.destroy()
        except Exception:
            pass

    def pump(self, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.root.update()
            if self.overlay.failure is not None:
                raise self.overlay.failure
            time.sleep(0.004)

    def grab(self):
        return self.ImageGrab.grab(all_screens=True).convert('RGB')

    def count(self, image, color, box):
        rgb = tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))
        raw = image.crop(box).tobytes()
        target = bytes(rgb)
        return sum(raw[offset:offset + 3] == target for offset in range(0, len(raw), 3))

    def blue(self, image, box):
        """Pixels of the pointer's own blue shades."""
        raw = image.crop(box).tobytes()
        return sum(raw[i + 2] > 225 and raw[i + 2] - raw[i] > 120 for i in range(0, len(raw), 3))

    def test_transparent_pointer_renders_click_through_hides_for_screenshot_and_cleans_up(self):
        overlay = self.overlay
        self.assertIsNone(overlay.failure)
        self.assertEqual(overlay.origin, (0, 0))
        self.assertEqual((overlay._width, overlay._height), self.grab().size)
        hwnd = overlay._hwnd
        style = int(self.get_style(hwnd, -20)) & 0xffffffff
        self.assertTrue(style & 0x20, 'WS_EX_TRANSPARENT')
        self.assertTrue(style & 0x80, 'WS_EX_TOOLWINDOW')
        self.assertTrue(style & 0x08000000, 'WS_EX_NOACTIVATE')
        foreground = self.foreground_before
        self.assertFalse(overlay._shown)
        self.assertFalse(self.IsWindowVisible(hwnd))

        width, height = overlay._width, overlay._height
        x, y = width - 70, max(240, height // 3)
        # The pointer rests at the click target, then at the drag endpoint.
        box = (x - 150, y - 40, x + 55, y + 140)
        baseline = self.grab()
        before = self.blue(baseline, box)
        evidence_dir = os.environ.get('SKYDIVE_GUI_SCREENSHOT_DIR')
        if evidence_dir:
            Path(evidence_dir).mkdir(parents=True, exist_ok=True)

        overlay.begin()
        self.pump(0.05)
        self.assertFalse(overlay._shown)
        self.assertFalse(self.IsWindowVisible(hwnd))
        self.assertFalse(overlay.failure)

        overlay.hit(x, y, 'click')
        self.pump(0.08)
        self.assertTrue(overlay._shown)
        self.assertTrue(self.IsWindowVisible(hwnd))
        self.assertIsNone(overlay.failure)
        self.assertTrue(int(self.get_style(hwnd, -20)) & 0x08000000, 'NOACTIVATE after first show')
        self.assertEqual(self.GetForegroundWindow(), foreground)
        clicked = self.grab()
        if evidence_dir:
            clicked.save(Path(evidence_dir) / 'cursor-click.png')
        self.assertGreater(self.blue(clicked, box) - before, 80)
        # Opaque pointer pixels still belong to an interaction-transparent window.
        hit_hwnd = self.WindowFromPoint(self.POINT(x + 8, y + 12))
        self.assertNotEqual(int(hit_hwnd or 0), int(hwnd))

        # Drag/stroke trail: bright blue while the path is active, then gone.
        start_x, start_y = x - 120, y + 50
        points = [(start_x + 8 * index, start_y + 3 * index + (2 if index % 3 == 0 else 0))
                  for index in range(20)]
        trail_box = (start_x - 8, start_y - 8, x + 8, y + 108)
        trail_before = self.count(clicked, TRAIL_BRIGHT, trail_box)
        overlay.begin()
        overlay.follow(points)
        self.pump(0.08)
        dragging = self.grab()
        if evidence_dir:
            dragging.save(Path(evidence_dir) / 'cursor-drag.png')
        self.assertGreater(self.count(dragging, TRAIL_BRIGHT, trail_box) - trail_before, 100)
        self.assertEqual(self.GetForegroundWindow(), foreground)
        self.pump(0.42)  # path finishes, trail fades after 0.22s; pointer remains
        self.assertTrue(overlay._shown)
        self.assertLessEqual(self.count(self.grab(), TRAIL_BRIGHT, trail_box) - trail_before, 15)

        # Screenshot path runs on a worker thread: suspend must confirm the hide.
        import threading
        result = {}

        def worker():
            result['allowed'] = overlay.suspend(timeout=1.5)
        thread = threading.Thread(target=worker)
        thread.start()
        self.pump(0.08)
        thread.join(1.5)
        self.assertEqual(result.get('allowed'), True)
        self.assertFalse(overlay._shown)
        self.assertFalse(self.IsWindowVisible(hwnd))
        suspended = self.grab()
        self.assertLessEqual(self.blue(suspended, box) - before, 10)
        overlay.resume()
        self.pump(0.08)
        self.assertTrue(overlay._shown)
        self.assertTrue(self.IsWindowVisible(hwnd))
        self.assertTrue(int(self.get_style(hwnd, -20)) & 0x08000000, 'NOACTIVATE after resume')
        resumed = self.grab()
        if evidence_dir:
            resumed.save(Path(evidence_dir) / 'cursor-resumed.png')
        self.assertGreater(self.blue(resumed, box) - before, 80)
        self.assertEqual(self.GetForegroundWindow(), foreground)

        overlay.end()
        self.pump(0.07)
        self.assertFalse(overlay._shown)
        self.assertFalse(self.IsWindowVisible(hwnd))
        ended = self.grab()
        self.assertLessEqual(abs(self.blue(ended, box) - before), 10)
        self.assertIsNone(overlay.failure)


if __name__ == '__main__':
    unittest.main()
