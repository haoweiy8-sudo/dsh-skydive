"""Circle a thing by its text, and arrange windows."""
import own_home  # noqa: F401
import unittest

from PIL import Image, ImageDraw

from marking import choose, close_up, from_close_up, ink, ring, shrink
from taskbar import ARRANGE, pick, placed


def sheet(marks, size=(400, 300), lines=()):
    """A picture with black boxes instead of characters, as a stand-in for the screen."""
    picture = Image.new('RGB', size, 'white')
    draw = ImageDraw.Draw(picture)
    for line in lines:
        draw.line(line, fill='#107c41', width=2)
    for left, top, right, bottom in marks:
        draw.rectangle((left, top, right - 1, bottom - 1), fill='black')
    return picture.crop


def inside(points, x, y):
    odd = False
    for (x1, y1), (x2, y2) in zip(points, points[1:]):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            odd = not odd
    return odd


class RingTests(unittest.TestCase):
    def test_the_whole_box_is_inside_and_the_next_row_is_not_touched(self):
        for box in ((184, 302, 193, 315), (176, 417, 193, 430), (10, 10, 310, 30), (50, 50, 52, 64), (0, 0, 900, 40)):
            points, rx, ry = ring(box)
            for x in (box[0], box[2]):
                for y in (box[1], box[3]):
                    self.assertTrue(inside(points, x, y), (box, x, y))
        points, _, _ = ring((184, 302, 193, 315))  # a digit in a table whose rows are 23 pixels high
        self.assertGreaterEqual(min(y for _, y in points) - 1.5, 315 - 23)
        self.assertLessEqual(max(y for _, y in points) + 1.5, 302 + 23)
        self.assertLess(ring((10, 10, 310, 30))[2], 32)  # a line of text does not get a balloon

    def test_a_cell_is_shrunk_to_its_text_without_the_frame(self):
        cell, digit = (100, 100, 180, 123), (167, 105, 176, 118)
        frame = [(100, 100, 180, 100), (100, 122, 180, 122), (100, 100, 100, 123), (179, 100, 179, 123)]
        self.assertEqual(shrink(cell, sheet([digit], lines=frame)), digit)
        self.assertEqual(shrink(cell, sheet([], lines=frame)), cell)
        self.assertIsNone(ink(Image.new('RGB', (30, 20), 'navy')))

    def test_the_nearest_match_is_meant(self):
        rows = [((184, 302 + 23 * i, 193, 315 + 23 * i), 0, str(i)) for i in range(3)]
        self.assertEqual(choose(rows, (190, 335))[0][2], '1')
        self.assertEqual(choose(rows, None), (None, 3))
        self.assertEqual(choose(rows[:1], None)[0][2], '0')
        self.assertEqual(choose([], (1, 1)), (None, 0))

    def test_a_place_in_the_magnified_picture_leads_back_to_the_screen(self):
        digit = (200, 150, 209, 163)
        screen = sheet([digit])
        jpeg, box = close_up((212, 160), (0, 0, 400, 300), screen)
        self.assertTrue(jpeg.startswith(b'\xff\xd8'))
        wide, high = box[2] - box[0], box[3] - box[1]
        spot = [(digit[0] - box[0]) / wide * 100 + 1, (digit[1] - box[1]) / high * 100 + 1,
                (digit[2] - box[0]) / wide * 100 + 1, (digit[3] - box[1]) / high * 100 + 1]
        self.assertEqual(from_close_up(spot, box, screen), digit)
        self.assertEqual(close_up((0, 0), (0, 0, 400, 300), screen)[1][:2], (0, 0))  # never beyond the screen
        with self.assertRaises(ValueError):
            from_close_up([5, 5, 5, 5], box, screen)


class WindowTests(unittest.TestCase):
    WINDOWS = [(1, '工作簿1  -  Excel', r'C:\\Office\\EXCEL.EXE'), (2, '我的家 — DeepSeek Harness', r'C:\\DSH\\DSH NEXT.exe'),
               (3, '百度 - 个人 - Microsoft Edge', r'C:\\Edge\\msedge.exe'),
               (4, '新建标签页 - 个人 - Microsoft Edge', r'C:\\Edge\\msedge.exe'),
               (5, 'Excel 教程 - 记事本', r'C:\\notepad.exe')]

    def test_a_window_is_found_by_title_app_or_file(self):
        for name, hwnd in (('工作簿1 - Excel', 1), ('excel', 1), ('DSH', 2), ('dsh next', 2), ('DeepSeek Harness', 2),
                           ('Edge', 3),
                           ('新建标签页', 4), ('EXCEL.EXE', 1), ('教程', 5)):
            self.assertEqual(pick(self.WINDOWS, name)[0], hwnd, name)
        for name in ('微信', '', '个'):
            with self.assertRaises(ValueError):
                pick(self.WINDOWS, name)

    def test_new_places_stay_on_the_screen(self):
        area = (0, 0, 1536, 816)
        self.assertEqual(placed('left', (100, 100, 500, 500), area), (0, 0, 768, 816))
        self.assertEqual(placed('right', (100, 100, 500, 500), area), (768, 0, 768, 816))
        self.assertEqual(placed('smaller', (0, 0, 1536, 816), area), (192, 102, 1152, 612))
        self.assertEqual(placed('larger', (0, 0, 1500, 800), area), (0, 0, 1536, 816))
        self.assertEqual(placed('larger', (1200, 600, 1500, 800), area)[2:], (400, 267))
        x, y, wide, high = placed('larger', (1200, 600, 1536, 816), area)
        self.assertTrue(x + wide <= 1536 and y + high <= 816)
        self.assertEqual({ARRANGE[word] for word in ('hide', 'minimise')}, {'minimize'})
        self.assertNotEqual(ARRANGE['show'], ARRANGE['restore'])  # bringing back must not change the size


if __name__ == '__main__':
    unittest.main()
