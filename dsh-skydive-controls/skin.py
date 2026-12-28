"""Look of the bar and the settings window: colours for light and dark Windows, and a few rounded widgets for Tk.

Rounded shapes are drawn four times larger with Pillow and scaled down, because Tk itself draws jagged edges.
Everything here runs on the Tk thread.
"""
import ctypes
from ctypes import wintypes
import tkinter as tk
from tkinter import font as tkfont

from PIL import Image, ImageDraw, ImageTk

from layered import BLUE_END, BLUE_TOP, Sprite, badge_picture, gradient, shadow_picture

LIGHT = {
    'bg': '#ffffff', 'field': '#f3f5f9', 'line': '#dde2ea', 'text': '#1a2230', 'soft': '#4f5b6b', 'faint': '#626d7e',
    'accent': '#2f62e6', 'accent_hover': '#2553cc', 'on_accent': '#ffffff', 'hover': '#e9edf4', 'off': '#9aa4b2',
    'track': '#c3cad5', 'raised': '#ffffff',
    'ok': '#08694a', 'busy': '#2f62e6', 'warn': '#8f5600', 'bad': '#b22a24', 'idle': '#98a2b1',
    'warn_bg': '#fff6e3', 'warn_line': '#f0d49a', 'bad_bg': '#fdeceb', 'bad_hover': '#f9dad8',
    'ok_bg': '#dff4ea', 'ok_hover': '#ccebdc',
    'pill': '#f5f6f8', 'work_bg': '#d9eeff', 'work_line': '#4a9bf2', 'hear_bg': '#e2f6ed', 'hear_line': '#62c39d',
}
DARK = {
    'bg': '#1c2029', 'field': '#282e3a', 'line': '#3a4250', 'text': '#eef2f8', 'soft': '#bac4d3', 'faint': '#929eb0',
    'accent': '#3a69e8', 'accent_hover': '#325fdb', 'on_accent': '#ffffff', 'hover': '#343c4b', 'off': '#6c7789',
    'track': '#566174', 'raised': '#465064',
    'ok': '#5cd6a6', 'busy': '#8fb1ff', 'warn': '#ffce85', 'bad': '#ff9d95', 'idle': '#7d8899',
    'warn_bg': '#382d18', 'warn_line': '#69532a', 'bad_bg': '#432829', 'bad_hover': '#553132',
    'ok_bg': '#1f3d33', 'ok_hover': '#285043',
    'pill': '#262b35', 'work_bg': '#17324e', 'work_line': '#3f86d6', 'hear_bg': '#1b372e', 'hear_line': '#3f8f70',
}
FAMILY = 'Microsoft YaHei UI'
SEND_TOP = '#2a86f2'
ICONS = {'settings': '\ue713', 'close': '\ue8bb', 'mic': '\ue720', 'send': '\ue74a', 'stop': '\ue71a',
         'down': '\ue70d', 'warning': '\ue7ba', 'square': '\ue73b'}
# kind: (background, background under the pointer, text)
KINDS = {'accent': ('accent', 'accent_hover', 'on_accent'), 'plain': ('field', 'hover', 'text'),
         'raised': ('raised', 'hover', 'text'), 'ghost': (None, 'hover', 'soft'),
         'danger': ('bad_bg', 'bad_hover', 'bad'),
         'live': ('ok_bg', 'ok_hover', 'ok'),
         'halt': ('text', 'soft', 'bg'),
         'go': ('accent', 'accent_hover', 'on_accent')}  # the send button: like accent, but shaded from top to bottom


def windows_is_light():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r'Software\Microsoft\Windows\CurrentVersion\Themes\Personalize') as key:
            return bool(winreg.QueryValueEx(key, 'AppsUseLightTheme')[0])
    except OSError:
        return True


def blend(one, two, part):
    """Colour between two #RRGGBB colours; part 0 is the first one."""
    pairs = ((int(one[i:i + 2], 16), int(two[i:i + 2], 16)) for i in (1, 3, 5))
    return '#' + ''.join(f'{round(a + (b - a) * part):02x}' for a, b in pairs)


class Skin:
    def __init__(self, root, light=None):
        self.light = windows_is_light() if light is None else light
        self.colors = LIGHT if self.light else DARK
        self.root = root
        self.factor = max(1.0, root.winfo_fpixels('1i') / 96)
        known = set(tkfont.families(root))
        self.icon_family = next((name for name in ('Segoe Fluent Icons', 'Segoe MDL2 Assets') if name in known), FAMILY)
        self._fonts, self._shapes = {}, {}
        self._shade, self._reshade = (self['pill'], self['line']), None

    def __getitem__(self, name):
        return self.colors[name]

    def px(self, size):
        return max(1, round(size * self.factor))

    def font(self, size=10, bold=False, icon=False):
        key = (size, bold, icon)
        if key not in self._fonts:
            self._fonts[key] = tkfont.Font(self.root, family=self.icon_family if icon else FAMILY, size=size,
                                           weight='bold' if bold else 'normal')
        return self._fonts[key]

    def shape(self, width, height, radius, fill, back, line=None, keep=True, top=None):
        """A rounded rectangle on a plain background, in screen pixels. ``top`` shades it from that colour to ``fill``."""
        key = (width, height, radius, fill, back, line, top)
        if key in self._shapes:
            return self._shapes[key]
        big = Image.new('RGB', (width * 4, height * 4), back)
        ImageDraw.Draw(big).rounded_rectangle((0, 0, width * 4 - 1, height * 4 - 1), min(radius * 4, height * 2),
                                              fill=fill,
                                              outline=line, width=4 * self.px(1) if line else 0)
        if top:
            mask = Image.new('L', big.size)
            ImageDraw.Draw(mask).rounded_rectangle((0, 0, width * 4 - 1, height * 4 - 1), min(radius * 4, height * 2),
                                                   fill=255)
            big.paste(gradient(big.size, top, fill, 0), (0, 0), mask)
        picture = ImageTk.PhotoImage(big.resize((width, height), Image.LANCZOS), master=self.root)
        if keep:
            self._shapes[key] = picture
        return picture

    def frame_window(self, window):
        """A title bar that fits the colours. Older Windows ignores it."""
        from annotations import toplevel_handle
        try:
            dark = ctypes.c_int(0 if self.light else 1)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(toplevel_handle(window)), 20, ctypes.byref(dark),
                                                       4)
        except (OSError, AttributeError):
            pass

    def cut_corners(self, window, radius):
        """Round the corners of a borderless window. Windows itself does so only with a working graphics driver."""
        from annotations import toplevel_handle
        gdi, user = ctypes.windll.gdi32, ctypes.windll.user32
        gdi.CreateRoundRectRgn.restype = wintypes.HANDLE
        user.SetWindowRgn.argtypes = (wintypes.HWND, wintypes.HANDLE, wintypes.BOOL)
        size = [None]

        def cut(_event=None):
            now = (window.winfo_width(), window.winfo_height())
            if now != size[0]:
                size[0] = now
                side = 2 * self.px(radius) + 2  # a little rounder than the panel: the shadow's smooth edge shows there
                user.SetWindowRgn(toplevel_handle(window),
                                  gdi.CreateRoundRectRgn(0, 0, now[0] + 1, now[1] + 1, side, side), True)
        window.bind('<Configure>', lambda event: cut() if event.widget is window else None, add='+')
        cut()

    def badge(self, size, back):
        if ('badge', size, back) not in self._shapes:
            self._shapes['badge', size, back] = ImageTk.PhotoImage(badge_picture(size, back), master=self.root)
        return self._shapes['badge', size, back]

    def shade(self, fill, line):
        """New colours of the bar; its smooth edge belongs to the picture of the shadow."""
        self._shade = fill, line
        if self._reshade:
            self._reshade()

    def add_shadow(self, window, radius):
        """A soft shadow that stays under a borderless window. It lets clicks through and is not in screenshots."""
        from annotations import exclude_from_capture, toplevel_handle
        shadow, margin, last = Sprite(), self.px(22), [None, None]
        exclude_from_capture(shadow.hwnd)

        def follow(_event=None):
            size = (window.winfo_width(), window.winfo_height(), *self._shade)
            if not window.winfo_viewable() or min(size[:2]) < 10:
                shadow.hide()
                return
            if size != last[0]:
                last[:] = size, shadow_picture(size[:2], margin, self.px(radius), *size[2:], not self.light)
            try:
                shadow.place(last[1], window.winfo_rootx() - margin, window.winfo_rooty() - margin,
                             below=toplevel_handle(window))
            except OSError:
                shadow.close()
        for event in ('<Configure>', '<Map>', '<Unmap>'):
            window.bind(event, lambda event: follow() if event.widget is window else None, add='+')
        window.bind('<Destroy>', lambda event: shadow.close() if event.widget is window else None, add='+')
        self._reshade = follow
        follow()
        return shadow


class Meter(tk.Canvas):
    """A thin line under the input while a task runs: how much of the limit is used, and a light that shows life."""

    def __init__(self, parent, skin, width):
        self._size = (skin.px(width), skin.px(4))
        super().__init__(parent, bg=parent.cget('bg'), highlightthickness=0, bd=0, width=self._size[0],
                         height=self._size[1])
        self.skin, self._at = skin, None
        self._picture = self.create_image(0, 0, anchor='nw')

    def show(self, part, now):
        """``part`` from 0 to 1. The light crosses the line every two seconds, in steps of 60 ms."""
        width, height = self._size
        at = (round(max(0.0, min(1.0, part)) * width), int(now / .06) % 34)
        if at == self._at:
            return
        self._at = at
        skin, back = self.skin, self.cget('bg')
        big = Image.new('RGB', (width * 2, height * 4), skin['hover'])
        filled = max(at[0], height)
        big.paste(gradient((filled * 2, height * 4), BLUE_TOP, BLUE_END).resize((filled * 2, height * 4)), (0, 0))
        glow = Image.new('L', (width // 3, 1))
        glow.putdata([round(150 * (1 - abs(2 * x / (width // 3) - 1)) ** 2) for x in range(width // 3)])
        glow = glow.resize((width * 2 // 3, height * 4))
        big.paste(BLUE_TOP, (round((at[1] / 33 * 1.34 - .34) * width * 2), 0), glow)
        mask = Image.new('L', big.size)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, width * 2 - 1, height * 4 - 1), height * 2, fill=255)
        out = Image.new('RGB', big.size, back)
        out.paste(big, (0, 0), mask)
        self._image = ImageTk.PhotoImage(out.resize((width, height), Image.LANCZOS), master=self)
        self.itemconfigure(self._picture, image=self._image)


class Pill(tk.Canvas):
    """A rounded button with an icon, a text or both."""

    def __init__(self, parent, skin, command, text='', icon=None, kind='plain', *, height=32, pad=12, least=0,
                 size=10, focus=False, tip=None):
        super().__init__(parent, bg=parent.cget('bg'), highlightthickness=0, bd=0, cursor='hand2', takefocus=focus)
        self.skin, self.command, self._height, self._pad, self._least, self._size = (skin, command, height, pad, least,
                size)
        self._look = {'text': text, 'icon': icon, 'kind': kind, 'enabled': True}
        self._over = False
        self._picture = self.create_image(0, 0, anchor='nw')
        self._icon = self.create_text(0, 0, anchor='w')
        self._text = self.create_text(0, 0, anchor='w')
        self.bind('<Enter>', lambda _: self._hover(True))
        self.bind('<Leave>', lambda _: self._hover(False))
        self.bind('<ButtonRelease-1>', self._release)
        if focus:
            for key in ('<Return>', '<space>'):
                self.bind(key, lambda _: self.press())
            for event in ('<FocusIn>', '<FocusOut>'):
                self.bind(event, lambda _: self.after_idle(self._draw))
        self.tip = Tip(self, skin, tip) if tip else None
        self._draw()

    def show(self, **look):
        """Change text, icon, kind or enabled; does nothing when that is how it looks already."""
        look = {**self._look, **look}
        if look != self._look:
            self._look = look
            self._draw()

    def press(self):
        if self._look['enabled']:
            self.command()
        return 'break'

    def _hover(self, over):
        self._over = over
        self._draw()

    def _release(self, event):
        if 0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height():
            self.press()

    def _draw(self):
        if not self.winfo_exists():
            return
        skin, look, back = self.skin, self._look, self.cget('bg')
        fill, over, ink = KINDS[look['kind']]
        fill = skin[fill] if fill else back
        if look['enabled'] and self._over:
            fill = skin[over]
        ink = skin[ink] if look['enabled'] else skin['off']
        if not look['enabled'] and look['kind'] != 'ghost':
            fill = skin['field'] if back != skin['field'] else skin['hover']
        height, gap = skin.px(self._height), skin.px(6)
        icon_font, text_font = skin.font(self._size, icon=True), skin.font(self._size)
        icon, text = ICONS.get(look['icon'], ''), look['text']
        icon_width = icon_font.measure(icon) if icon else 0
        text_width = text_font.measure(text) if text else 0
        inside = icon_width + text_width + (gap if icon and text else 0)
        width = max(inside + 2 * skin.px(self._pad) if text else height, skin.px(self._least))
        ringed = str(self.cget('takefocus')) == '1' and self.focus_get() is self
        self.itemconfigure(self._picture, image=skin.shape(
            width, height, height // 2, fill, back, skin['text'] if ringed else None,
            top=SEND_TOP if look['kind'] == 'go' and look['enabled'] else None))
        left = (width - inside) // 2
        self.itemconfigure(self._icon, text=icon, font=icon_font, fill=ink)
        self.coords(self._icon, left, height // 2)
        self.itemconfigure(self._text, text=text, font=text_font, fill=ink)
        self.coords(self._text, left + (icon_width + gap if icon else 0), height // 2)
        self.configure(width=width, height=height, cursor='hand2' if look['enabled'] else 'arrow')


class Card(tk.Frame):
    """A rounded panel. Put widgets into ``inner``; the size follows them."""

    def __init__(self, parent, skin, fill='field', line='line', radius=12, padx=12, pady=8, back=None):
        super().__init__(parent, bg=back or parent.cget('bg'))
        self.skin, self._fill, self._line, self._radius = skin, fill, line, skin.px(radius)
        self._size = None
        self.picture = tk.Label(self, bd=0, bg=skin[fill])
        self.picture.place(x=0, y=0, relwidth=1, relheight=1)
        self.inner = tk.Frame(self, bg=skin[fill])
        self.inner.pack(fill='both', expand=True, padx=skin.px(padx), pady=skin.px(pady))
        self.bind('<Configure>', lambda event: self._fit(event.width, event.height))

    def line(self, name):
        if name != self._line:
            self._line = name
            if self._size:
                self._paint()

    def dress(self, fill, line):
        self._fill, self._line = fill, line
        for part in (self.picture, self.inner):
            part.configure(bg=self.skin[fill])
        if self._size:
            self._paint()

    def behind(self, colour):
        """The colour around the round corners."""
        self.configure(bg=colour)
        if self._size:
            self._paint()

    def _fit(self, width, height):
        if (width, height) != self._size and min(width, height) > 2:
            self._size = (width, height)
            self._paint()

    def _paint(self):
        self._image = self.skin.shape(*self._size, self._radius, self.skin[self._fill], self.cget('bg'),
                                      self.skin[self._line], keep=False)
        self.picture.configure(image=self._image)


class Switch(tk.Canvas):
    """An on/off switch that also answers to the keyboard."""

    def __init__(self, parent, skin, value):
        self._width, self._height = skin.px(38), skin.px(22)
        super().__init__(parent, bg=parent.cget('bg'), highlightthickness=0, bd=0, cursor='hand2', takefocus=1,
                         width=self._width, height=self._height)
        self.skin, self._on = skin, bool(value)
        self._picture = self.create_image(0, 0, anchor='nw')
        self.bind('<Button-1>', lambda _: self.flip())
        self.bind('<space>', lambda _: self.flip())
        for event in ('<FocusIn>', '<FocusOut>'):
            self.bind(event, lambda _: self.after_idle(self._draw))
        self._draw()

    def get(self):
        return self._on

    def flip(self):
        self._on = not self._on
        self._draw()

    def _draw(self):
        if not self.winfo_exists():
            return
        width, height, edge = self._width * 4, self._height * 4, 4 * self.skin.px(3)
        big = Image.new('RGB', (width, height), self.cget('bg'))
        draw = ImageDraw.Draw(big)
        ringed = self.focus_get() is self
        draw.rounded_rectangle((0, 0, width - 1, height - 1), height // 2,
                               fill=self.skin['accent' if self._on else 'track'],
                               outline=self.skin['text'] if ringed else None,
                               width=4 * self.skin.px(1) if ringed else 0)
        knob = height - 2 * edge
        left = width - edge - knob if self._on else edge
        draw.ellipse((left, edge, left + knob, edge + knob), fill='#ffffff')
        self._image = ImageTk.PhotoImage(big.resize((self._width, self._height), Image.LANCZOS), master=self)
        self.itemconfigure(self._picture, image=self._image)


class Segment(tk.Canvas):
    """A few choices side by side, one of them selected. ``options`` is a list of (key, text)."""

    def __init__(self, parent, skin, options, value, changed=None, cell=76):
        self._cell, self._height = skin.px(cell), skin.px(30)
        super().__init__(parent, bg=parent.cget('bg'), highlightthickness=0, bd=0, cursor='hand2', takefocus=1,
                         width=self._cell * len(options), height=self._height)
        self.skin, self._keys, self._changed = skin, [key for key, _ in options], changed
        self._at = self._keys.index(value)
        self._track, self._thumb = self.create_image(0, 0, anchor='nw'), self.create_image(0, 0, anchor='nw')
        self._texts = [self.create_text(round((i + .5) * self._cell), self._height // 2, text=text, font=skin.font(9))
                       for i, (_, text) in enumerate(options)]
        self.bind('<Button-1>', lambda event: self.pick(event.x // self._cell))
        self.bind('<Left>', lambda _: self.pick(self._at - 1))
        self.bind('<Right>', lambda _: self.pick(self._at + 1))
        for event in ('<FocusIn>', '<FocusOut>'):
            self.bind(event, lambda _: self.after_idle(self._draw))
        self._draw()

    def get(self):
        return self._keys[self._at]

    def pick(self, index):
        self._at = max(0, min(len(self._keys) - 1, index))
        self._draw()
        if self._changed:
            self._changed(self.get())

    def _draw(self):
        if not self.winfo_exists():
            return
        skin, edge, back = self.skin, self.skin.px(3), self.cget('bg')
        ground = skin['hover'] if back == skin['field'] else skin['field']
        ringed = self.focus_get() is self
        self.itemconfigure(self._track, image=skin.shape(self._cell * len(self._keys), self._height, skin.px(9), ground,
                                                         back,
                                                         skin['text'] if ringed else None))
        self.itemconfigure(self._thumb, image=skin.shape(self._cell - 2 * edge, self._height - 2 * edge, skin.px(7),
                                                         skin['raised'], ground, skin['line']))
        self.coords(self._thumb, self._at * self._cell + edge, edge)
        for i, item in enumerate(self._texts):
            self.itemconfigure(item, fill=skin['text' if i == self._at else 'soft'])


class Tip:
    """A short explanation under the pointer after a moment, for buttons that show only an icon."""

    def __init__(self, widget, skin, text):
        self.widget, self.skin, self.text = widget, skin, text
        self.window = self.timer = None
        widget.bind('<Enter>', self._soon, add='+')
        for event in ('<Leave>', '<ButtonPress-1>', '<Destroy>'):
            widget.bind(event, self._hide, add='+')

    def _soon(self, _event):
        self._hide()
        self.timer = self.widget.after(450, self._show)

    def _show(self):
        from annotations import exclude_from_capture, toplevel_handle
        self.timer = None
        skin, window = self.skin, tk.Toplevel(self.widget)
        self.window = window
        window.withdraw()
        window.overrideredirect(True)
        window.attributes('-topmost', True)
        tk.Label(window, text=self.text, bg=skin['text'], fg=skin['bg'], font=skin.font(9), padx=skin.px(8),
                 pady=skin.px(3)).pack()
        window.update_idletasks()
        x = self.widget.winfo_rootx() + (self.widget.winfo_width() - window.winfo_reqwidth()) // 2
        y = self.widget.winfo_rooty() - window.winfo_reqheight() - skin.px(6)
        if y < 0:  # no space above the bar at the upper edge
            y = self.widget.winfo_rooty() + self.widget.winfo_height() + skin.px(10)
        window.geometry(f'+{max(0, x)}+{y}')
        exclude_from_capture(toplevel_handle(window))
        window.deiconify()

    def _hide(self, _event=None):
        if self.timer:
            self.widget.after_cancel(self.timer)
        if self.window:
            self.window.destroy()
        self.window = self.timer = None
