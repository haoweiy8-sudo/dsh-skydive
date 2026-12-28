"""The bar and the settings window: what they show, and what the settings window gives back. No window becomes visible."""
import own_home  # noqa: F401  (first: keeps the tests out of the real memory)
import gc
from types import SimpleNamespace
import tkinter as tk
import unittest
from unittest.mock import patch

import annotations
import skin as looks
import voice
from bar_view import BarView
from settings import Settings
from settings_window import SettingsWindow, grouped


def light_of(colour):
    parts = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    parts = [p / 12.92 if p <= .04045 else ((p + .055) / 1.055) ** 2.4 for p in parts]
    return .2126 * parts[0] + .7152 * parts[1] + .0722 * parts[2]


def contrast(one, two):
    a, b = sorted((light_of(one), light_of(two)), reverse=True)
    return (a + .05) / (b + .05)


class ColourTests(unittest.TestCase):
    def test_every_text_can_be_read_in_both_modes(self):
        pairs = [('text', 'bg'), ('soft', 'bg'), ('faint', 'bg'), ('text', 'field'), ('faint', 'field'),
                 ('soft', 'field'),
                 ('ok', 'bg'), ('busy', 'bg'), ('warn', 'bg'), ('bad', 'bg'), ('on_accent', 'accent'),
                 ('on_accent', 'accent_hover'),
                 ('bad', 'bad_bg'), ('bad', 'bad_hover'), ('ok', 'ok_bg'), ('ok', 'ok_hover'), ('text', 'warn_bg'),
                 ('text', 'ok_bg'),
                 ('text', 'raised'), ('text', 'hover'), ('soft', 'hover'), ('bg', 'text'), ('ok', 'hear_bg'),
                 *((ink, ground) for ink in ('text', 'soft', 'warn', 'bad')
                   for ground in ('pill', 'work_bg', 'hear_bg'))]
        self.assertEqual(set(looks.LIGHT), set(looks.DARK))
        for name, colours in (('light', looks.LIGHT), ('dark', looks.DARK)):
            for ink, ground in pairs:
                with self.subTest(mode=name, ink=ink, ground=ground):
                    self.assertGreaterEqual(contrast(colours[ink], colours[ground]), 4.5)

    def test_reply_panels_stay_inside_their_box(self):
        points = annotations.rounded((10, 20, 110, 60), 12)
        self.assertEqual((min(points[::2]), max(points[::2]), min(points[1::2]), max(points[1::2])), (10, 110, 20, 60))


class WindowTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.clean)
        self.skin = looks.Skin(self.root, light=True)

    def clean(self):
        self.root.destroy()
        self.root = self.skin = self.view = None
        gc.collect()  # Tcl ends the process when another test's thread frees its interpreter


class BarViewTests(WindowTests):
    def setUp(self):
        super().setUp()
        self.calls, self.typing = [], False
        def call(name): return lambda *args: self.calls.append((name, *args))
        self.view = BarView(self.root, self.skin, **{name: call(name) for name in (
            'mic', 'stop', 'takeover', 'settings', 'close', 'send', 'answer', 'moved')}, typing=lambda: self.typing)

    def buttons(self, **changes):
        self.view.show_buttons(**{**dict(working=False, mic_on=False, mic_text='开麦', mic_enabled=True, armed=False,
                                         can_take_over=False), **changes})
        self.root.update_idletasks()

    def test_stop_is_there_only_while_working(self):
        for working in (False, True, False):
            self.buttons(working=working)
            self.assertEqual(bool(self.view.halt.winfo_manager()), working)
        self.view.halt.press()
        self.assertEqual(self.calls, [('stop',)])

    def test_a_disabled_button_does_nothing(self):
        self.buttons(mic_enabled=False)
        self.view.mic.press(), self.view.takeover.press()
        self.assertEqual(self.calls, [])
        self.buttons(can_take_over=True)
        self.view.mic.press(), self.view.takeover.press()
        self.assertEqual(self.calls, [('mic',), ('takeover',)])

    def test_a_question_appears_once_and_counts_down_quietly(self):
        self.assertEqual([self.view.show_question(text) for text in ('发送？ 20', '发送？ 19', None, '删除？ 20')],
                         [True, False, False, True])
        self.assertTrue(self.view.ask.winfo_manager())
        pills = [w for w in self.view.ask.inner.winfo_children() if isinstance(w, looks.Pill)]
        for pill in pills:
            pill.press()
        self.assertEqual(self.calls, [('answer', True), ('answer', False)])

    def shown(self, *names):
        self.root.update_idletasks()
        return [name for name in names if getattr(self.view, name).winfo_manager()]

    def test_it_is_only_a_small_pill_until_there_is_something_to_read(self):
        view, parts = self.view, ('ask', 'info', 'meter', 'drawer', 'go', 'halt')
        self.buttons(), view.show_status('控制电脑', 'idle'), view.show_hint('提示', 'soft'), view.refresh()
        self.assertEqual(self.shown(*parts), [])
        small = self.root.winfo_reqwidth(), self.root.winfo_reqheight()
        self.assertLess(small[0], self.skin.px(330))
        self.assertLess(small[1], self.skin.px(56))
        view.show_hint('任务没有完成', 'warn')
        self.assertEqual(self.shown(*parts), ['info'])
        self.assertGreater(self.root.winfo_reqwidth(), small[0])
        view.toggle(True), view.show_work(True, .3)
        self.assertEqual(self.shown(*parts), ['info', 'meter', 'drawer'])
        view.toggle(False), view.show_work(True, .3)
        self.assertEqual(self.shown(*parts), [], 'a problem that was read goes away with the drawer')
        self.assertEqual((self.root.winfo_reqwidth(), self.root.winfo_reqheight()), small)
        view.show_hint('另一个问题', 'warn')
        self.assertEqual(self.shown(*parts), ['info'])

    def test_a_failure_is_told_in_words_and_a_remark_goes_away(self):
        self.view.show_hint('提示', 'soft'), self.view.show_status('麦克风不可用', 'bad')
        self.assertEqual((self.shown('info'), self.view.info.cget('text')), (['info'], '麦克风不可用'))
        self.view.show_status('控制电脑', 'idle'), self.view.show_hint('已记住', 'note')
        self.assertEqual(self.shown('info'), ['info'])
        self.view._note -= 60
        self.view.refresh()
        self.assertEqual(self.shown('info'), [])

    def test_the_send_button_comes_with_the_text_and_the_placeholder_leaves_for_an_input_method(self):
        view = self.view
        view.entry.insert(0, '整理图片'), view.refresh()
        self.assertEqual(self.shown('go', 'placeholder'), ['go'])
        view.entry.delete(0, 'end'), view.refresh()
        self.assertEqual(self.shown('go', 'placeholder'), ['placeholder'])
        with patch.object(self.root, 'focus_displayof', return_value=view.entry):
            self.typing = True
            view.refresh()
            self.typing = False
            view.refresh()
            self.assertEqual(self.shown('placeholder'), [], 'it would lie under the letters of the input method')
        view.refresh()
        self.assertEqual(self.shown('placeholder'), ['placeholder'])

    def test_a_click_on_the_mark_opens_the_drawer_and_a_pull_moves_the_bar(self):
        view, at = self.view, lambda x, y: SimpleNamespace(widget=self.view.badge, x_root=x, y_root=y)
        view.place()
        view._grab(at(50, 50)), view._drag(at(52, 51)), view._drop(at(52, 51))
        self.assertTrue(view.open)
        for button, name in ((view.shut, 'close'), (view.gear, 'settings')):
            button.press()
            self.assertEqual(self.calls.pop(), (name,))
        self.assertFalse(view.open)
        view._grab(at(50, 50)), view._drag(at(150, 250)), view._drop(at(150, 250))
        self.assertFalse(view.open)
        self.assertEqual(self.calls.pop(), ('moved', view._middle, view._home))

    def test_nothing_is_drawn_again_without_a_change(self):
        self.buttons(), self.view.show_hint('提示', 'soft'), self.view.show_status('待命', 'idle'), self.view.refresh()
        with patch.object(looks.Pill, '_draw', side_effect=AssertionError), \
                patch.object(self.view.info, 'configure', side_effect=AssertionError):
            self.buttons(), self.view.show_hint('提示', 'soft'), self.view.show_status('待命', 'idle'), self.view.refresh()


class SettingsWindowTests(WindowTests):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(tk.Toplevel, 'deiconify'))
        self.enterContext(patch.object(tk.Toplevel, 'focus_force'))
        self.saved = []

    def open(self, settings):
        window = SettingsWindow(self.root, settings, self.saved.append, None, self.skin, fetch=lambda: [])
        self.addCleanup(lambda: window.window.winfo_exists() and window.close())
        return window

    def test_saving_without_a_change_keeps_every_setting(self):
        for settings in (Settings(), Settings(model='a/b', actionSpeed='fast', modelSpeed='standard', hotkey='',
                                              instructions='简短\n回答',
                                              memory=False, confirm=False, yieldToUser=False, early=False,
                                              keepFocus=False, usagePause=0)):
            self.open(settings).commit()
            self.assertEqual(self.saved.pop(), settings)

    def test_every_control_reaches_the_saved_settings(self):
        window = self.open(Settings())
        window.choices['actionSpeed'].pick(0), window.choices['modelSpeed'].pick(1)
        window.switches['confirm'].flip(), window.choose('x/y  —  Y · 未配置密钥')
        window.lines['usagePause'].delete(0, 'end'), window.lines['usagePause'].insert(0, '20000')
        window.commit()
        got = self.saved.pop()
        self.assertEqual((got.actionSpeed, got.modelSpeed, got.confirm, got.model, got.usagePause),
                         ('deliberate', 'standard', False, 'x/y', 20000))

    def test_a_long_model_list_is_grouped_and_every_model_can_be_chosen(self):
        items = ([{'id': 'deepseek-flash', 'label': 'Flash'}]
                 + [{'id': f'{p}/m{i}'} for p in ('a', 'b') for i in range(20)])
        window = self.open(Settings())
        window.models = items
        window._poll()
        self.assertEqual(window.menu.index('end'), 2)
        window.menu.invoke(0)
        self.assertEqual(window.values()['model'], 'deepseek-flash')
        window.menu.nametowidget(window.menu.entrycget(2, 'menu')).invoke(19)
        self.assertEqual(window.values()['model'], 'b/m19')
        self.assertEqual(sum(len(group) for _, group in grouped(items)), 41)
        self.assertEqual(grouped(items[:5]), [(None, items[:5])])

    def test_a_wrong_value_is_explained_and_not_saved(self):
        window = self.open(Settings())
        window.lines['usagePause'].insert(0, 'x')
        window.commit()
        self.assertEqual(self.saved, [])
        self.assertIn('用量提醒', window.message.cget('text'))


class LimitTests(unittest.TestCase):
    def test_the_taskbar_picture_is_the_pointer(self):
        from pathlib import Path
        from PIL import Image
        import layered
        with Image.open(Path(layered.__file__).with_name('pointer.ico')) as icon:
            self.assertTrue({(16, 16), (24, 24), (30, 30), (32, 32), (48, 48), (256, 256)} <= icon.info['sizes'])
            icon.size = (48, 48)
            picture = icon.convert('RGBA')
        self.assertEqual((picture.getpixel((47, 2))[3], picture.getpixel((2, 45))[3]), (0, 0), 'clear around the arrow')
        red, _, blue, solid = picture.getpixel((18, 18))
        self.assertTrue(solid == 255 and blue > 200 > red)

    def test_a_task_may_take_10000_steps(self):
        from skydive_agent.config import load_config
        self.assertEqual(voice.configure(load_config()).agent.max_steps_per_task, 10000)


if __name__ == '__main__':
    unittest.main()
