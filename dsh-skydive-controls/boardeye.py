"""Read a Chinese chess board from the picture of a window, without a model.

The lines of the board give its place. At the beginning of a game every piece stands on a known point, so the program
learns there what each piece looks like in this very window. Later positions are compared with what it has learned.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

import xiangqi
from xiangqi import BLACK, HIGH, POINTS, RED, WIDE

SMALLEST, LARGEST = 22, 150  # pixels between two lines
SIDE, SLACK = 28, 3  # size of a learned picture, and how far a piece may lie beside its point, in its pixels
STRONG = (1, 2, 4, 5, 7, 8)  # rows whose line can be seen at the beginning of a game


class NotFound(ValueError):
    """There is no board here, or it does not stand as at the beginning. The text says so to the user."""


@dataclass(frozen=True)
class Grid:
    """Where the lines are: the first column and row, and the distance between lines."""
    x: float
    y: float
    dx: float
    dy: float

    def at(self, p):
        r, c = divmod(p, WIDE)
        return self.x + c * self.dx, self.y + r * self.dy


def _ridges(gray, axis):
    """Thin lines: pixels that differ in the same way from both sides. Lines along `axis` 1 are horizontal."""
    best = np.zeros(gray.shape, bool)
    for d in (3, 5):
        a = gray - np.roll(gray, d, 1 - axis)
        b = gray - np.roll(gray, -d, 1 - axis)
        best |= (a * b > 0) & (np.minimum(abs(a), abs(b)) > 14)
    return best


def _comb(score, count, steps, used=None):
    """Best (worth, start, step) of `count` equally spaced lines; a comb is as good as its weakest line."""
    used = np.array(used if used is not None else range(count))
    wide = score.copy()
    for d in (1, 2):  # a step is not a whole number of pixels
        wide[d:] = np.maximum(wide[d:], score[:-d])
        wide[:-d] = np.maximum(wide[:-d], score[d:])
    out = []
    for step in steps:
        last = len(score) - int(np.ceil(step * (count - 1))) - 1
        if last <= 0:
            continue
        starts = np.arange(last)
        rows = wide[starts[:, None] + np.round(used * step).astype(int)[None, :]]
        worth = rows.min(1) + .05 * rows.mean(1)
        for start in np.argsort(-worth)[:3]:
            out.append((float(worth[start]), int(start), float(step)))
    return sorted(out, reverse=True)


def _fit(score, start, step, lines):
    """The same comb with the exact middle of each line."""
    spots = []
    for k in lines:
        middle = start + k * step
        low, high = max(0, int(middle) - 4), min(len(score), int(middle) + 6)
        part = score[low:high].astype(float)
        part = np.where(part > .5 * part.max(), part, 0) if len(part) and part.max() > 0 else part
        spots.append((k, low + float((part * np.arange(len(part))).sum() / part.sum()) if part.sum() else middle))
    slope, begin = np.polyfit([k for k, _ in spots], [s for _, s in spots], 1)
    return float(begin), float(slope)


def find(picture, near=None):
    """The places that look like the lines of a board, the best first."""
    pixels = np.asarray(picture.convert('RGB')).astype(np.float32)
    gray = pixels @ np.array((.3, .59, .11), np.float32)
    high, wide = gray.shape
    upright, flat = _ridges(gray, 0), _ridges(gray, 1)
    most = min(LARGEST, (wide - 2) / 8, (high - 2) / 9)
    if most < SMALLEST:
        return []
    steps = np.arange(SMALLEST, most, .25) if near is None else np.arange(max(SMALLEST, near * .5), min(most, near * 2), .25)
    found = []
    for worth, x, step in _comb(upright.sum(0).astype(np.float32), WIDE, steps)[:40]:
        if worth < 2.5 * step:
            break
        if any(abs(x - g[1].x) < 4 and abs(step - g[1].dx) < 1 for g in found):
            continue
        inside = flat[:, x:int(x + 8 * step) + 1].sum(1).astype(np.float32)
        rows = _comb(inside, HIGH, np.arange(max(SMALLEST, step * .86), step * 1.16, .25), STRONG)
        if not rows or rows[0][0] < 1.6 * step:
            continue
        seen, y, tall = rows[0]
        columns = upright[max(0, int(y)):int(y + 9 * tall) + 1].sum(0).astype(np.float32)
        x0, dx = _fit(columns, x, step, range(WIDE))
        y0, dy = _fit(inside, y, tall, STRONG)
        found.append((worth / step / 9 + seen / step / 8, Grid(x0, y0, dx, dy)))
    return [grid for _, grid in sorted(found, key=lambda item: -item[0])]


def _patch(pixels, grid, p, size, reach):
    """The surroundings of a point, scaled to `size`, without interpolation beyond the picture."""
    x, y = grid.at(p)
    across = x + np.linspace(-reach, reach, size) * grid.dx
    down = y + np.linspace(-reach, reach, size) * grid.dy
    high, wide = pixels.shape[:2]
    across, down = np.clip(across, 0, wide - 1.001), np.clip(down, 0, high - 1.001)
    x0, y0 = across.astype(int), down.astype(int)
    fx, fy = (across - x0)[None, :, None], (down - y0)[:, None, None]
    a, b = pixels[y0][:, x0], pixels[y0][:, x0 + 1]
    c, d = pixels[y0 + 1][:, x0], pixels[y0 + 1][:, x0 + 1]
    return (a * (1 - fx) + b * fx) * (1 - fy) + (c * (1 - fx) + d * fx) * fy


def _off_lines():
    """Parts of a point where a board has no lines: neither the cross nor the diagonals of the palace."""
    v = np.linspace(-.3, .3, 25)
    x, y = np.meshgrid(v, v)
    return (x * x + y * y < .09) & (abs(x) > .07) & (abs(y) > .07) & (abs(abs(x) - abs(y)) > .06)


_FREE = _off_lines()


def _fullness(pixels, grid, p):
    """How much there is beside the lines of a point: little on an empty one, much on a piece."""
    return _patch(pixels, grid, p, 25, .3)[_FREE].std(0).max()


def busy(pixels, grid):
    return np.array([_fullness(pixels, grid, p) for p in range(POINTS)])


def _flat(part):
    part = part - part.mean()
    return (part / (np.sqrt((part * part).sum()) + 1e-6)).ravel()


def _redness(part):
    """How red the writing is: the strokes are the darkest fifth or the most coloured part of a piece."""
    ink = part.reshape(-1, 3)
    dark = ink[np.argsort(ink.sum(1))[:len(ink) // 6]]
    return float((dark[:, 0] - dark[:, 1:].mean(1)).mean())


class Eye:
    """Knows the pieces of one window. `position` gives the board as red sees it, whichever way it is shown."""

    def __init__(self, grid, flipped, looks, colours, limit):
        self.grid, self.flipped, self.looks, self.colours, self.limit = grid, flipped, looks, colours, limit
        self.kinds = list(looks)
        self.known = np.stack([looks[k] for k in self.kinds])
        self.sure = np.ones(POINTS)
        self.last = None  # the picture before, and what was read from it

    def point(self, p):
        """Place of a point of the position in the picture."""
        return self.grid.at(POINTS - 1 - p if self.flipped else p)

    def position(self, picture):
        """What stands on each point. A move changes few of them, so only points that look different are read again."""
        pixels = np.asarray(picture.convert('RGB'))
        size = SIDE + 2 * SLACK
        reach = .34 * size / SIDE
        last, self.last = self.last, None
        if last is not None and last[0].shape == pixels.shape:
            board, self.sure = list(last[1]), last[2].copy()
            again = [p for p in range(POINTS) if (part := self._around(p, reach, pixels)) and not np.array_equal(pixels[part], last[0][part])]
        else:
            board, self.sure, again = ['.'] * POINTS, np.ones(POINTS), range(POINTS)
        for p in again:
            at = POINTS - 1 - p if self.flipped else p
            board[at], self.sure[p] = '.', 1
            if _fullness(pixels, self.grid, p) < self.limit:
                continue
            around = _patch(pixels, self.grid, p, size, reach)
            views = np.stack([_flat(around[i:i + SIDE, j:j + SIDE]) for i in range(0, 2 * SLACK + 1, 1) for j in range(0, 2 * SLACK + 1, 1)])
            alike = (self.known @ views.T).max(1)
            red = _redness(around[SLACK:-SLACK, SLACK:-SLACK])
            middle, apart = (self.colours[RED] + self.colours[BLACK]) / 2, abs(self.colours[RED] - self.colours[BLACK]) / 2
            lean = np.clip((red - middle) / apart, -1, 1) * (1 if self.colours[RED] > self.colours[BLACK] else -1)
            worth = alike + np.array([.15 * lean if k.isupper() else -.15 * lean for k in self.kinds])
            order = np.argsort(-worth)
            best = order[0]
            self.sure[p] = worth[best] - worth[order[1]]
            if alike[best] >= .45:
                board[at] = self.kinds[best]
        self.last = pixels, tuple(board), self.sure.copy()
        return board

    def _around(self, p, reach, pixels):
        """The part of the picture that `_patch` looks at for this point."""
        x, y = self.grid.at(p)
        wide, high = reach * self.grid.dx, reach * self.grid.dy
        edge = lambda n, most: int(min(max(n, 0), most))
        return (slice(edge(y - high, pixels.shape[0] - 2), edge(y + high, pixels.shape[0] - 2) + 2),
                slice(edge(x - wide, pixels.shape[1] - 2), edge(x + wide, pixels.shape[1] - 2) + 2))

    def moved_to(self, grid):
        return Eye(grid, self.flipped, self.looks, self.colours, self.limit)


def _openings():
    """The start, and every position after one move of red, which may have been made already."""
    start = xiangqi.parse(xiangqi.START)
    return [(start, None)] + [(xiangqi.after(start, m), m) for m in xiangqi.legal(start, RED)]


def learn(picture, grids=None):
    """(eye, position, the move that red has already made or None). Raises NotFound."""
    pixels = np.asarray(picture.convert('RGB')).astype(np.float32)
    grids = find(picture) if grids is None else grids
    if not grids:
        raise NotFound('没有找到象棋棋盘')
    for grid in grids[:6]:
        right, low = grid.at(POINTS - 1)
        if grid.x < 0 or grid.y < 0 or right >= pixels.shape[1] or low >= pixels.shape[0]:
            continue
        full = busy(pixels, grid)
        best = None
        for board, move in _openings():
            for flipped in (False, True):
                there = np.array([c != '.' for c in (board[::-1] if flipped else board)])
                gap = full[there].min() - full[~there].max()
                if best is None or gap > best[0]:
                    best = gap, there, board
        gap, there, _ = best
        if gap <= 0:
            continue
        limit = full[~there].max() + gap * .4
        tones = np.array([_redness(_patch(pixels, grid, p, SIDE, .34)) if there[p] else 0 for p in range(POINTS)])
        up, down = np.median(tones[:27][there[:27]]), np.median(tones[63:][there[63:]])
        if abs(up - down) < 12:
            continue  # both sides look the same
        flipped = up > down
        shown = there[::-1] if flipped else there
        fits = [(board, move) for board, move in _openings() if all((c != '.') == bool(s) for c, s in zip(board, shown))]
        if not fits:
            continue
        board, move = fits[0]
        looks = {}
        for p, piece in enumerate(board):
            if piece != '.':
                looks.setdefault(piece, []).append(_patch(pixels, grid, POINTS - 1 - p if flipped else p, SIDE, .34))
        eye = Eye(grid, flipped, {k: _flat(np.mean(v, 0)) for k, v in looks.items()},
                  {RED: float(max(up, down)), BLACK: float(min(up, down))}, limit)
        if eye.position(picture) == board:
            return eye, board, move
    raise NotFound('找到了像棋盘的格子，但没有认出开局的站位')
