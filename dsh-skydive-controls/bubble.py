"""The text under the bar: what the model says, letter by letter, and what it is doing right now.

A dot drops out of the bar, opens into a rounded panel and runs ahead of the words. ``layout`` and the pictures are plain
functions; ``Bubble`` belongs to the Tk thread. The window is click-through and is not in screenshots.
"""
from functools import lru_cache
import math
import os
import re

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

from layered import BLUE_END, Sprite, _filled, _rgb

FONTS = ('msyh.ttc', 'YuGothM.ttc', 'malgun.ttf', 'segoeui.ttf', 'seguisym.ttf', 'seguiemj.ttf')
WIDTH, GAP, TASKBAR = 590, 9, 50  # width of the bar, space between the bar and the panel, height of the taskbar
SIZES = ((13, WIDTH, 8), (12, 680, None), (11, 760, None), (10, 820, None))  # points, width, most lines
LETTERS_PER_S, LONGEST_S, OPEN_S, FADE_S = 45, 2.5, .2, .22
OPAQUE = 244
_WORD = re.compile(r"[A-Za-z0-9_./:@%&+#'’\-]+|\s|.", re.S)
_CLOSING = set('，。！？、；：）」』】》”’…,.!?;:)]}%')


class Type:
    """One font size. Letters that the first font lacks come from the next one that has them."""

    def __init__(self, size):
        self.size, self._fonts, self._known = size, {}, {}

    def _font(self, name):
        if name not in self._fonts:
            try:
                self._fonts[name] = ImageFont.truetype(os.path.join(os.environ.get('WINDIR', r'C:\Windows'), 'Fonts',
                        name), self.size)
            except OSError:
                self._fonts[name] = None
        return self._fonts[name]

    def _letter(self, letter):
        if letter not in self._known:
            fonts = [font for font in map(self._font, FONTS) if font] or [ImageFont.load_default(self.size)]
            font = next((f for f in fonts if letter.isspace() or not self._missing(f, letter)), fonts[0])
            self._known[letter] = font, font.getlength(letter)
        return self._known[letter]

    @staticmethod
    def _missing(font, letter):
        got, none = font.getmask(letter), font.getmask('\U0010fffe')
        return got.size == none.size and bytes(got) == bytes(none)

    def width(self, text):
        return sum(self._letter(letter)[1] for letter in text)

    def draw(self, canvas, x, baseline, text, ink):
        run, font = '', None
        for letter in text + '\0':
            other = self._letter(letter)[0] if letter != '\0' else None
            if other is not font and run:
                canvas.text((x, baseline), run, fill=ink, font=font, anchor='ls')
                x, run = x + self.width(run), ''
            run, font = run + letter, other


@lru_cache(8)
def typeface(size):
    return Type(size)


def wrap(text, width, measure):
    """Lines that fit. Words stay whole, and a line does not begin with a closing mark."""
    lines = []
    for part in text.replace('\r', '').replace('\t', ' ').split('\n'):
        line, used = '', 0
        for word in _WORD.findall(part):
            size = measure(word)
            if line and used + size > width and word not in _CLOSING:
                lines.append(line.rstrip())
                line, used = '', 0
                if word.isspace():
                    continue
            while size > width and len(word) > 1:  # a very long word or address
                fits = next((n for n in range(len(word) - 1, 1, -1) if measure(word[:n]) <= width), 1)
                lines.append(word[:fits])
                word = word[fits:]
                size = measure(word)
            line, used = line + word, used + size
        lines.append(line.rstrip())
    while len(lines) > 1 and not lines[-1]:
        lines.pop()
    return lines


class Layout:
    """Where the words of one text go, for a panel no higher than ``most`` pixels."""

    def __init__(self, text, scale, most, step=False):
        px = lambda size: round(size * scale)
        self.step = step
        self.across, self.down = px(16 if step else 20), px(7 if step else 11)
        for points, width, count in ((10.5, WIDTH - 40, 1),) if step else SIZES:
            self.type = typeface(round(points * 96 / 72 * scale))
            self.line = round(self.type.size * 1.56)
            self.dot = round(self.type.size * (.5 if step else .72))
            # the dot and its distance from the words
            self.after = self.dot + round(self.type.size * (.55 if step else .3))
            self.lines = wrap(text, px(width) - 2 * self.across - self.after, self.type.width)
            fits = max(1, (most - 2 * self.down) // self.line)
            if len(self.lines) <= min(count or fits, fits):
                break
        else:
            keep = min(fits, 1 if step else fits)
            self.lines = self.lines[:keep]
            self.lines[-1] = self.lines[-1][:-1].rstrip() + '…'
        self.count = sum(map(len, self.lines))
        self.widths = [math.ceil(self.type.width(line)) for line in self.lines]
        self.height = len(self.lines) * self.line + 2 * self.down
        self.width = self.size(self.count, True)[0]

    def size(self, letters, dot):
        """Panel size when this many letters are visible."""
        if self.step:
            return self.widths[0] + self.after + 2 * self.across, self.height
        wide, rows = 0, 0
        for line, width in zip(self.lines, self.widths):
            rows += 1
            if letters <= len(line):  # the line that is being written
                part = self.type.width(line[:letters])
                wide = max(wide, part + (self.after if dot else 0))
                break
            wide, letters = max(wide, width), letters - len(line)
        height = max(1, rows) * self.line + 2 * self.down
        return max(math.ceil(wide) + 2 * self.across, height), height

    def draw(self, canvas, left, top, letters, ink, dot):
        """Write the visible letters; returns the middle of the dot behind (or, for a step, before) them."""
        left, top = left + self.across, top + self.down
        base = round(self.line * .5 + self.type.size * .36)
        if self.step:
            self.type.draw(canvas, left + self.after, top + base, self.lines[0][:letters], ink)
            return left + self.dot / 2, top + self.line / 2
        end = left, top
        for row, line in enumerate(self.lines):
            part = line[:letters]
            self.type.draw(canvas, left, top + row * self.line + base, part, ink)
            end = left + self.type.width(part), top + row * self.line
            if letters <= len(line):
                break
            letters -= len(line)
        return end[0] + self.after - self.dot / 2, end[1] + self.line / 2


@lru_cache(8)
def tile(radius, margin, fill, ink):
    """The smallest rounded panel with its shadow; ``stretch`` makes any size of it."""
    side = 2 * radius + 2
    whole = side + 2 * margin

    def shape(inset):
        big = Image.new('L', (whole * 4, whole * 4))
        low, high = (margin + inset) * 4, (margin + side - inset) * 4 - 1
        ImageDraw.Draw(big).rounded_rectangle((low, low, high, high), (radius - inset) * 4, fill=255)
        return big.resize((whole, whole), Image.LANCZOS)
    body, inner = shape(0), shape(1)
    soft = ImageChops.offset(body, 0, margin // 4).filter(ImageFilter.GaussianBlur(margin / 2.7))
    out = Image.new('RGBA', (whole, whole), (8, 16, 38, 0))
    out.putalpha(ImageChops.multiply(soft, ImageChops.invert(body)).point(lambda v: v * 92 // 255))
    face = _filled(Image.new('RGB', out.size, fill), body.point(lambda v: v * OPAQUE // 255))
    edge = _filled(Image.new('RGB', out.size, ink), ImageChops.subtract(body, inner).point(lambda v: v * 30 // 255))
    face.alpha_composite(edge)
    out.alpha_composite(face)
    return out


def stretch(picture, corner, size):
    width, height = size
    side, out = picture.width, Image.new('RGBA', size)
    xs = ((0, corner, 0, corner), (corner, corner + 1, corner, width - corner),
          (side - corner, side, width - corner, width))
    ys = ((0, corner, 0, corner), (corner, corner + 1, corner, height - corner),
          (side - corner, side, height - corner, height))
    for left, right, x, x_end in xs:
        for top, bottom, y, y_end in ys:
            if x_end > x and y_end > y:
                part = picture.crop((left, top, right, bottom))
                out.paste(part if part.size == (x_end - x, y_end - y)
                          else part.resize((x_end - x, y_end - y), Image.NEAREST), (x, y))
    return out


@lru_cache(64)
def disc(size, colour, strength):
    big = Image.new('L', (size * 4, size * 4))
    ImageDraw.Draw(big).ellipse((0, 0, size * 4 - 1, size * 4 - 1), fill=round(255 * strength / 8))
    return _filled(Image.new('RGB', (size, size), colour), big.resize((size, size), Image.LANCZOS))


def soften(ink, fill, part):
    return '#' + ''.join(f'{round(a + (b - a) * part):02x}' for a, b in zip(_rgb(ink), _rgb(fill)))


class Bubble:
    """One panel under ``root``. ``show`` says what it should hold, ``step`` moves it a little closer to that."""

    def __init__(self, root, scale, protect, sprite=Sprite):
        self.root, self.scale, self._protect, self._make = root, scale, protect, sprite
        self.sprite = None
        self.want = None       # (text, ink, fill, step)
        self.alive = False     # something is still going on: the dot stays and beats
        self.layout = self.box = None
        self._size = self._look = None
        self._shift = 0.0      # left edge, measured from the middle of the bar
        self._letters = 0.0
        self._opened = self._gone = self._last = None
        self._part = 1.0       # visibility while fading

    def px(self, size):
        return round(size * self.scale)

    @property
    def room(self):
        """Pixels that the bar should leave free under itself."""
        return self.layout.height + self.px(2 * GAP) if self.want and self.layout else 0

    def show(self, text, ink, fill, step=False, alive=False):
        self.alive = alive
        want = (text, ink, fill, step) if text else None
        if want == self.want:
            return
        old, self.want = self.want, want
        if want is None:
            return
        self._gone = None
        self._part = 1.0
        if old is None or old[0] != text or old[3] != step or self.layout is None:
            most = self.root.winfo_screenheight() - self._bar()[3] - self.px(TASKBAR + 3 * GAP)
            self.layout, self._letters = Layout(text, self.scale, most, step), 0.0

    def _bar(self):
        """Middle, lower edge, width and height of the bar in screen pixels."""
        root = self.root
        if root.winfo_viewable():
            return (root.winfo_rootx() + root.winfo_width() // 2, root.winfo_rooty() + root.winfo_height(),
                    root.winfo_width(), root.winfo_height())
        return root.winfo_screenwidth() // 2, root.winfo_screenheight() - self.px(190), 0, 0

    def step(self, now):
        """Draw the next picture if anything moves. True while an animation runs."""
        passed = 0 if self._last is None else min(.1, now - self._last)
        self._last = now
        if self.layout is None:
            return False
        if self.want is None:
            self._gone = now if self._gone is None else self._gone
            self._part = 1 - (now - self._gone) / FADE_S
            if self._part <= 0:
                self.hide()
                return False
        layout = self.layout
        if self._opened is None:
            self._opened, self._shift = now, -layout.width / 2
            self._size = [layout.height if layout.step else layout.line + 2 * layout.down] * 2
        opening = min(1.0, (now - self._opened) / OPEN_S)
        writing = self._letters < layout.count
        if writing and opening == 1:
            self._letters = min(layout.count, self._letters + max(LETTERS_PER_S, layout.count / LONGEST_S) * passed)
        letters = int(self._letters)
        dot = writing or self.alive or layout.step
        goal = (*layout.size(letters, dot), -layout.width / 2)
        if opening == 1:
            ease = 1 - .5 ** (passed / .028)
            now_at = (*self._size, self._shift)
            width, height, self._shift = (b if abs(b - a) < 1 else a + (b - a) * ease for a, b in zip(now_at, goal))
            # never behind the words, slower when it gets smaller
            self._size = [max(width, goal[0]), max(height, goal[1])]
        still = opening == 1 and not writing and (*self._size, self._shift) == goal
        beat = 8
        if self.alive and not writing or layout.step:
            beat = 3 + round(5 * abs(now * 1.2 % 2 - 1))
        look = (round(self._size[0]), round(self._size[1]), letters, dot, beat, round(opening, 2), round(self._part, 2),
                self.want, id(layout))
        if look != self._look:
            self._look = look
            self._picture = self._draw(layout, letters, dot, beat, opening)
        self.follow()
        return not still or self.want is None

    def _draw(self, layout, letters, dot, beat, opening):
        ink, fill = self.want[1:3] if self.want else self._colours
        self._colours = ink, fill
        margin, width, height = self.px(18), round(self._size[0]), round(self._size[1])
        radius = min(self.px(23), layout.line // 2 + layout.down, width // 2 - 1, height // 2 - 1)
        out = stretch(tile(radius, margin, fill, ink), margin + radius, (width + 2 * margin, height + 2 * margin))
        canvas = ImageDraw.Draw(out)
        x, y = layout.draw(canvas, margin, margin, letters, soften(ink, fill, .22) if layout.step else ink, dot)
        if dot:
            spot = disc(layout.dot, BLUE_END if layout.step else ink, beat)
            out.alpha_composite(spot, (round(x - layout.dot / 2), round(y - layout.dot / 2)))
        if opening < 1:  # the drop that comes out of the bar
            grown = .25 + .75 * (1 - (1 - opening) ** 3)
            small = out.resize((max(1, round(out.width * grown)), max(1, round(out.height * grown))), Image.LANCZOS)
            out = Image.new('RGBA', out.size)
            out.paste(small, ((out.width - small.width) // 2, 0))
        if self._part < 1:
            out.putalpha(out.getchannel('A').point(lambda v: round(v * self._part)))
        self._margin = margin
        return out

    def follow(self, _event=None):
        """Stay under the bar, also while the user drags it."""
        if self.layout is None or self._look is None:
            return
        if self.sprite is None:
            self.sprite = self._make()
            self._protect(self.sprite.hwnd)
        middle, bottom, *_ = self._bar()
        width, height = self._size
        screen = self.root.winfo_screenwidth()
        left = round(max(self.px(6), min(middle + self._shift, screen - self.layout.width - self.px(6))))
        top = bottom + self.px(GAP)
        self.box = left, top, left + round(width), top + round(height)
        self.sprite.place(self._picture, left - self._margin, top - self._margin)

    def hide(self):
        """At once, without fading."""
        if self.sprite is not None:
            self.sprite.hide()
        self.layout = self.box = self.want = self._look = self._opened = self._gone = None
        self._letters, self._part = 0.0, 1.0
