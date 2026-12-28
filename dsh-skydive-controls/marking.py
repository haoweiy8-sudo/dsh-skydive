"""Circle a thing on the screen by its text, exactly.

A model that sees a scaled-down screenshot is off by a few pixels, which is a whole row in a table, and its own
drawings never appear in its screenshots. So the model only says what to circle and roughly where. The text is looked
up in the window, its real box is shrunk to the pixels of the text, and the ring is laid around that. Where a window
does not tell its text (pictures, remote desktops), the model gets that spot magnified once and points again.
"""
from __future__ import annotations

import io
import math

from targets import DOCUMENT, EDIT, PRESSABLE, SLIDER, TEXT, norm, similar, Control

DATA, LIST, TREE, HEADER, HEADERS, PICTURE, GROUP, TAB, LINK = (50029, 50007, 50024, 50034, 50035, 50006, 50026, 50019,
                                                                50005)
# These boxes are often much larger than the text in them: a table cell, a row of a list, a line of a page.
ROOMY = (DATA, LIST, TREE, HEADER, HEADERS, TEXT, GROUP, TAB, LINK)
NEAR = 60  # pixels; a whole match this close needs no further search
ZOOM, ZOOM_SIDE = 6, (90, 56)  # half the magnified part of the screen, in pixels


def ink(picture):
    """Box of everything that is not background, in pixels of the picture; None for an empty one."""
    import numpy
    pixels = numpy.asarray(picture.convert('RGB')).astype(int)
    if not pixels.size:
        return None
    rough = (pixels // 24 * (1, 100, 10000)).sum(2)
    # a bold digit can cover most of a small box
    border = numpy.concatenate((rough[0], rough[-1], rough[:, 0], rough[:, -1]))
    values, counts = numpy.unique(border, return_counts=True)
    ground = pixels[rough == values[counts.argmax()]].mean(0)
    mask = abs(pixels - ground).max(2) > 60
    if mask.shape[0] > 4:
        mask[:, mask.mean(0) > .95] = False  # lines of a table and frames
    if mask.shape[1] > 4:
        mask[mask.mean(1) > .95] = False
    down, across = mask.any(1).nonzero()[0], mask.any(0).nonzero()[0]
    return (int(across[0]), int(down[0]), int(across[-1]) + 1, int(down[-1]) + 1) if len(down) else None


def grab(box):
    from PIL import ImageGrab
    return ImageGrab.grab(tuple(map(int, box)), all_screens=True)


def shrink(box, picture=grab, edge=3):
    """The part of the box that the text really covers."""
    left, top, right, bottom = box
    edge = edge if min(right - left, bottom - top) > 4 * edge else 0  # the frame of a selected cell
    inner = left + edge, top + edge, right - edge, bottom - edge
    found = ink(picture(inner))
    return (inner[0] + found[0], inner[1] + found[1], inner[0] + found[2], inner[1] + found[3]) if found else box


def ring(box, stroke=3.0, steps=48):
    """(points, half width, half height) of an oval with the whole box inside and little more."""
    left, top, right, bottom = box
    wide, high = max(1.0, (right - left) / 2), max(1.0, (bottom - top) / 2)
    long, short = max(wide, high), min(wide, high)
    a = long + max(3.0, .1 * long + .4 * short)
    b = short / math.sqrt(1 - (long / a) ** 2)  # goes through the corners of the box
    a, b = a + stroke / 2 + 1, b + stroke / 2 + 1
    b = max(b, .75 * a) if long < 30 else b  # around a single character it looks like a circle
    rx, ry = (a, b) if wide >= high else (b, a)
    x, y = (left + right) / 2, (top + bottom) / 2
    return [[x + rx * math.cos(2 * math.pi * i / steps), y + ry * math.sin(2 * math.pi * i / steps)]
            for i in range(steps + 1)], rx, ry


def away(box, at):
    """Distance from a point to a box."""
    return math.hypot(max(box[0] - at[0], 0, at[0] - box[2]), max(box[1] - at[1], 0, at[1] - box[3]))


def choose(found, at):
    """The match that is meant: the nearest one; without a place there must be only one. (match or None, how many)"""
    if at is None:
        return (found[0] if len(found) == 1 else None), len(found)
    return min(found, key=lambda item: (away(item[0], at), (item[0][2] - item[0][0]) * (item[0][3] - item[0][1])),
               default=None), len(found)


class Finder:
    """The part that asks Windows. Matches are (box, kind, name)."""

    def __init__(self, bg):
        self.bg = bg

    def _all(self, root, condition):
        uia = self.bg._Uia.client()
        cache = uia.CreateCacheRequest()
        for prop in (30001, 30003, 30005, 30022, 30045):
            cache.AddProperty(prop)
        found = uia.ElementFromHandle(root).FindAllBuildCache(4, condition(uia), cache)
        for item in map(found.GetElement, range(min(found.Length, 4000))):
            box = item.CachedBoundingRectangle
            if not item.CachedIsOffscreen and box.right > box.left and box.bottom > box.top:
                yield ((box.left, box.top, box.right, box.bottom), int(item.CachedControlType),
                       str(item.CachedName or '').strip(),
                       str(item.GetCachedPropertyValue(30045) or '').strip())

    def whole(self, root, text):
        """Controls and cells whose whole name or content is the text."""
        def condition(uia):
            return uia.CreateOrCondition(uia.CreatePropertyConditionEx(30005, text, 1),
                                         uia.CreatePropertyConditionEx(30045, text, 1))
        return [(box, kind, name) for box, kind, name, _ in self._all(root, condition)
                if kind not in (DOCUMENT, 50032, 50033)]

    def written(self, root, text):
        """Places in running text: a word of a page or of a document. Whole words win over parts of longer ones."""
        uia, words, parts = self.bg._Uia.client(), [], []
        wanted = uia.CreateOrCondition(uia.CreatePropertyCondition(30003, DOCUMENT),
                                       uia.CreatePropertyCondition(30003, EDIT))
        areas = uia.ElementFromHandle(root).FindAll(4, wanted)
        for area in map(areas.GetElement, range(min(areas.Length, 12))):
            pattern = None if area.CurrentIsOffscreen else self.bg._Uia.pattern(area, 10014, 'IUIAutomationTextPattern')
            seen = pattern.GetVisibleRanges() if pattern is not None else None
            for part in map(seen.GetElement, range(min(seen.Length, 200))) if seen else ():
                rest = part.Clone()
                for _ in range(60):
                    hit = rest.FindText(text, False, True)
                    if not hit:
                        break
                    flat = list(hit.GetBoundingRectangles() or ())
                    boxes = [tuple(map(round, (x, y, x + w, y + h)))
                             for x, y, w, h in zip(*[iter(flat)] * 4) if w > 0 and h > 0]
                    if boxes:
                        word = hit.Clone()
                        word.ExpandToEnclosingUnit(2)
                        full = norm(word.GetText(80)).strip(' ,;:，；：。、()（）"\'')
                        (words if len(text) > 3 or full == norm(text) else parts).append((boxes[0], TEXT, text))
                    rest.MoveEndpointByRange(0, hit, 1)  # go on behind this one
        return words or parts

    def alike(self, root, text):
        """Controls whose name contains the text, or is written a little differently."""
        def condition(uia):
            out = None
            for kind in (*PRESSABLE, EDIT, SLIDER, TEXT, DATA, HEADER, HEADERS, PICTURE, GROUP):
                one = uia.CreatePropertyCondition(30003, kind)
                out = one if out is None else uia.CreateOrCondition(out, one)
            return out
        return [(box, kind, name or value) for box, kind, name, value in self._all(root, condition)
                if any(one and (norm(one) == norm(text) or similar(text, Control(one))) for one in (name, value))]

    def find(self, screen, text, at=None):
        """((box, kind, name) or None, how many there are)"""
        roots = [screen.root_at(*at)] if at else []
        if not any(roots):
            roots = [root for root, _ in screen.windows()[:3]]
        many = 0
        for root in roots:
            found = []
            for search in (self.whole, self.written, self.alike):
                try:
                    more = search(root, text)
                except Exception:
                    continue  # this window does not answer such a question
                # Only what can be seen: not scrolled out of view, not covered by another window.
                found += [item for item in more if screen.root_at((item[0][0] + item[0][2]) // 2,
                        (item[0][1] + item[0][3]) // 2) == root]
                if found and (search == self.written or at is None or away(choose(found, at)[0][0], at) <= NEAR):
                    break
            hit, many = choose(found, at)
            if hit or many:
                return hit, many
        return None, many


def close_up(at, bounds, picture=grab):
    """(JPEG, box on the screen) of the surroundings of a point, magnified."""
    from PIL import Image
    x = min(max(at[0], bounds[0] + ZOOM_SIDE[0]), bounds[2] - ZOOM_SIDE[0])
    y = min(max(at[1], bounds[1] + ZOOM_SIDE[1]), bounds[3] - ZOOM_SIDE[1])
    box = x - ZOOM_SIDE[0], y - ZOOM_SIDE[1], x + ZOOM_SIDE[0], y + ZOOM_SIDE[1]
    part, out = picture(box).convert('RGB'), io.BytesIO()
    part.resize((part.width * ZOOM, part.height * ZOOM), Image.LANCZOS).save(out, 'JPEG', quality=88)
    return out.getvalue(), box


def from_close_up(zoom, box, picture=grab):
    """The box on the screen for [left, top, right, bottom] in percent of the magnified picture."""
    left, top, right, bottom = (min(100.0, max(0.0, float(value))) for value in zoom)
    if right - left < .5 or bottom - top < .5:
        raise ValueError('empty box')
    wide, high = (box[2] - box[0]) / 100, (box[3] - box[1]) / 100
    spare = 2  # the model cuts close
    spot = tuple(map(round, (max(box[0], box[0] + left * wide - spare), max(box[1], box[1] + top * high - spare),
                             min(box[2], box[0] + right * wide + spare), min(box[3], box[1] + bottom * high + spare))))
    return shrink(spot, picture, 0)
