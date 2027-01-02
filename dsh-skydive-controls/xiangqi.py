"""Chinese chess: the rules, the names of moves and a player for casual games. Pure calculation, nothing here touches the screen.

A position is a list of 90 letters, row by row from the black side to the red one. Red is written in capitals:
K general, A advisor, B elephant, N horse, R chariot, C cannon, P soldier. '.' is an empty point.
"""
from __future__ import annotations

import random
import time

START = 'rnbakabnr/9/1c5c1/p1p1p1p1p/9/9/P1P1P1P1P/1C5C1/9/RNBAKABNR'
RED, BLACK = 'red', 'black'
SIDES = {RED: '红方', BLACK: '黑方'}
WIDE, HIGH, POINTS = 9, 10, 90
MATE = 100_000
LEVELS = {'easy': (2, .6), 'normal': (4, 1.6), 'hard': (6, 4.0)}  # (depth, seconds) of the search


def parse(text):
    board = []
    for row in text.split(' ')[0].split('/'):
        for c in row:
            board += ['.'] * int(c) if c.isdigit() else [c]
    if len(board) != POINTS:
        raise ValueError('not a position')
    return board


def write(board):
    rows = []
    for r in range(HIGH):
        out, empty = '', 0
        for c in board[r * WIDE:(r + 1) * WIDE]:
            if c == '.':
                empty += 1
            else:
                out, empty = out + (str(empty) if empty else '') + c, 0
        rows.append(out + (str(empty) if empty else ''))
    return '/'.join(rows)


def other(side):
    return BLACK if side == RED else RED


def owner(piece):
    return None if piece == '.' else RED if piece.isupper() else BLACK


def _inside(r, c):
    return 0 <= r < HIGH and 0 <= c < WIDE


def _tables():
    rays, horse, steps = [], [], {}
    for p in range(POINTS):
        r, c = divmod(p, WIDE)
        rays.append(tuple(tuple((r + k * dr) * WIDE + c + k * dc for k in range(1, 10) if _inside(r + k * dr, c + k * dc))
                          for dr, dc in ((-1, 0), (1, 0), (0, -1), (0, 1))))
        horse.append(tuple(((r + dr // 2 if abs(dr) == 2 else r) * WIDE + (c + dc // 2 if abs(dc) == 2 else c), (r + dr) * WIDE + c + dc)
                           for dr, dc in ((-2, -1), (-2, 1), (2, -1), (2, 1), (-1, -2), (1, -2), (-1, 2), (1, 2))
                           if _inside(r + dr, c + dc)))
        for red in (True, False):
            palace = range(7, 10) if red else range(0, 3)
            home = range(5, 10) if red else range(0, 5)
            steps['K' if red else 'k', p] = tuple((r + dr) * WIDE + c + dc for dr, dc in ((-1, 0), (1, 0), (0, -1), (0, 1))
                                                  if r + dr in palace and 3 <= c + dc <= 5)
            steps['A' if red else 'a', p] = tuple((r + dr) * WIDE + c + dc for dr in (-1, 1) for dc in (-1, 1)
                                                  if r + dr in palace and 3 <= c + dc <= 5)
            steps['B' if red else 'b', p] = tuple(((r + dr // 2) * WIDE + c + dc // 2, (r + dr) * WIDE + c + dc)
                                                  for dr in (-2, 2) for dc in (-2, 2) if r + dr in home and 0 <= c + dc < WIDE)
            ahead = -1 if red else 1
            crossed = r <= 4 if red else r >= 5
            steps['P' if red else 'p', p] = tuple((r + dr) * WIDE + c + dc for dr, dc in ((ahead, 0), *(((0, -1), (0, 1)) if crossed else ()))
                                                  if _inside(r + dr, c + dc))
    return rays, horse, steps


_RAYS, _HORSE, _STEPS = _tables()


def reach(board, red):
    """Every move by the way the pieces go, [(from, to)]. Leaving one's own general in danger is not looked at here."""
    out = []
    for p, piece in enumerate(board):
        if piece == '.' or piece.isupper() != red:
            continue
        kind = piece.upper()
        if kind == 'R':
            for ray in _RAYS[p]:
                for q in ray:
                    there = board[q]
                    if there == '.':
                        out.append((p, q))
                        continue
                    if there.isupper() != red:
                        out.append((p, q))
                    break
        elif kind == 'C':
            for ray in _RAYS[p]:
                jumped = False
                for q in ray:
                    there = board[q]
                    if not jumped:
                        if there == '.':
                            out.append((p, q))
                        else:
                            jumped = True
                    elif there != '.':
                        if there.isupper() != red:
                            out.append((p, q))
                        break
        elif kind in 'NB':
            for leg, q in _HORSE[p] if kind == 'N' else _STEPS[piece, p]:
                if board[leg] == '.' and (board[q] == '.' or board[q].isupper() != red):
                    out.append((p, q))
        else:
            for q in _STEPS[piece, p]:
                if board[q] == '.' or board[q].isupper() != red:
                    out.append((p, q))
            if kind == 'K':  # the generals must not face each other: the one to move could take the other
                for q in _RAYS[p][0 if red else 1]:
                    if board[q] != '.':
                        if board[q] == ('k' if red else 'K'):
                            out.append((p, q))
                        break
    return out


def after(board, move):
    board = list(board)
    board[move[1]], board[move[0]] = board[move[0]], '.'
    return board


def checked(board, side):
    """The general of this side can be taken now, or is gone."""
    king = 'K' if side == RED else 'k'
    if king not in board:
        return True
    at = board.index(king)
    return any(q == at for _, q in reach(board, side != RED))


def legal(board, side):
    if ('K' if side == RED else 'k') not in board:
        return []
    return [move for move in reach(board, side == RED) if not checked(after(board, move), side)]


def over(board, side):
    """Who has won when `side` is to move, or None. Without a legal move one has lost, in check or not."""
    return None if legal(board, side) else other(side)


def between(old, new):
    """The moves (by the way pieces go) that lead from one position to the other; normally one or none."""
    changed = [p for p in range(POINTS) if old[p] != new[p]]
    if len(changed) != 2:
        return None
    for a, b in (changed, changed[::-1]):
        if old[a] != '.' and new[a] == '.' and new[b] == old[a]:
            return a, b
    return None


_NAMES = {'K': '帅', 'A': '仕', 'B': '相', 'N': '马', 'R': '车', 'C': '炮', 'P': '兵',
          'k': '将', 'a': '士', 'b': '象', 'n': '马', 'r': '车', 'c': '炮', 'p': '卒'}
_DIGITS = '一二三四五六七八九'


def name(board, move):
    """The usual name of a move: 炮二平五, 马8进7, 前车进一."""
    (a, b), piece = move, board[move[0]]
    red = piece.isupper()
    (r1, c1), (r2, c2) = divmod(a, WIDE), divmod(b, WIDE)

    def digit(n):
        return _DIGITS[n - 1] if red else str(n)

    def file(c):
        return WIDE - c if red else c + 1
    ahead = r1 - r2 if red else r2 - r1
    same = sorted((p for p in range(POINTS) if board[p] == piece and p % WIDE == c1), key=lambda p: p if red else -p)
    if len(same) > 1 and piece.upper() in 'RNCP':
        at = same.index(a)
        words = ('前', '后') if len(same) == 2 else ('前', '中', '后') if len(same) == 3 else tuple(_DIGITS)
        begin = words[at] + _NAMES[piece]
    else:
        begin = _NAMES[piece] + digit(file(c1))
    if ahead == 0:
        return f'{begin}平{digit(file(c2))}'
    slanted = piece.upper() in 'NBA'
    return f'{begin}{"进" if ahead > 0 else "退"}{digit(file(c2) if slanted else abs(ahead))}'


# --- the player ---------------------------------------------------------------------------------

_WORTH = {'K': 10_000, 'R': 900, 'C': 450, 'N': 410, 'A': 120, 'B': 120, 'P': 60}


def _places():
    """What a piece is worth on each point, seen from red."""
    worth = {}
    for kind, base in _WORTH.items():
        for p in range(POINTS):
            r, c = divmod(p, WIDE)
            middle, forward = 4 - abs(c - 4), 9 - r
            bonus = 0
            if kind == 'P':
                bonus = (0 if forward < 5 else 45 + 9 * middle + (6 * (forward - 5) if forward < 9 else -30)) + (6 if forward < 5 and c == 4 else 0)
            elif kind == 'N':
                bonus = 7 * middle + 7 * min(forward, 7) - (22 if forward == 0 else 0) - (12 if c in (0, 8) else 0)
            elif kind == 'R':
                bonus = 4 * middle + 4 * min(forward, 7) - (16 if forward == 0 and c in (0, 8) else 0)
            elif kind == 'C':
                bonus = 7 * middle + (8 if forward == 2 and c == 4 else 0) + (2 if forward else -6)
            elif kind == 'K':
                bonus = (12 if c == 4 else 0) - 14 * forward
            elif kind in 'AB':
                bonus = 8 if c == 4 else 0
            worth[kind, p] = base + bonus
    return worth


def _values():
    seen = _places()
    return {(piece, p): seen[piece, p] if piece.isupper() else -seen[piece.upper(), POINTS - 1 - p]
            for kind in _WORTH for piece in (kind, kind.lower()) for p in range(POINTS)}


_VALUE = _values()


class _Late(Exception):
    pass


class Player:
    """Looks a few moves ahead. Strong enough for a friendly game, not for a tournament."""

    def __init__(self, level='normal', *, seconds=None, seed=None):
        self.depth, self.seconds = LEVELS.get(level, LEVELS['normal'])
        self.seconds = self.seconds if seconds is None else seconds
        self.level, self.random, self.looked = level, random.Random(seed), 0

    def choose(self, board, side, seen=(), stop=lambda: False):
        """A legal move, or None when there is none. `seen`: positions after earlier moves of this side, as written."""
        moves = legal(board, side)
        if not moves:
            return None
        board, red = list(board), side == RED
        past = {}
        for text in seen:
            past[text] = past.get(text, 0) + 1
        fresh = [m for m in moves if past.get(write(after(board, m)), 0) < 2]  # no endless repetition by this side
        moves = fresh or moves
        self.until, self.stop, self.killers, self.table, self.looked = time.monotonic() + self.seconds, stop, {}, {}, 0
        total = sum(_VALUE[piece, p] for p, piece in enumerate(board) if piece != '.') * (1 if red else -1)
        ranked = sorted(moves, key=lambda m: -self._guess(board, m))
        best = ranked[0]
        scores = {}
        for depth in range(1, self.depth + 1):
            try:
                low, found = -MATE * 2, {}
                for move in ranked:
                    worth = -self._search_after(board, move, red, depth - 1, -MATE * 2, -(low - self._loose(depth)), total, 1)
                    found[move] = worth
                    low = max(low, worth)
            except _Late:
                break
            scores = found
            ranked.sort(key=lambda m: -found[m])
            best = ranked[0]
            if found[best] > MATE // 2 or len(ranked) == 1:
                break
        if self.level == 'easy' and scores:  # a beginner does not always see the best move
            near = [m for m in ranked if scores.get(m, -MATE) > scores[best] - 60]
            return self.random.choice(near)
        if scores and scores[best] < MATE // 2:
            near = [m for m in ranked if scores.get(m, -MATE) >= scores[best] - 4]
            return self.random.choice(near)
        return best

    @staticmethod
    def _loose(depth):
        return 5  # so that moves that are nearly as good get a true score as well

    @staticmethod
    def _guess(board, move):
        taken = board[move[1]]
        return 0 if taken == '.' else 10 * _WORTH[taken.upper()] - _WORTH[board[move[0]].upper()] / 10 + 1000

    def _search_after(self, board, move, red, depth, low, high, total, ply):
        a, b = move
        piece, taken = board[a], board[b]
        change = _VALUE[piece, b] - _VALUE[piece, a] - (_VALUE[taken, b] if taken != '.' else 0)
        if taken in 'kK' and taken != '.':
            return -(MATE - ply)
        board[b], board[a] = piece, '.'
        try:
            return self._search(board, not red, depth, low, high, -(total + (change if red else -change)), ply)
        finally:
            board[a], board[b] = piece, taken

    def _search(self, board, red, depth, low, high, total, ply):
        """The worth of a position for the side to move. Taking a general ends it, which also covers stalemate."""
        self.looked += 1
        if self.looked % 512 == 0 and (time.monotonic() > self.until or self.stop()):
            raise _Late
        quiet = depth <= 0
        key = None
        if quiet:
            if total >= high or ply > 14:
                return total
            low = max(low, total)
            best = total
        else:
            best = -MATE * 2
            key = ''.join(board), red
            known = self.table.get(key)
            if known and known[0] >= depth and (known[2] == 0 or known[2] > 0 and known[1] >= high):
                return known[1]
        moves = reach(board, red)
        if quiet:
            moves = [m for m in moves if board[m[1]] != '.']
        first, killer = (self.table.get(key) or (0, 0, 0, None))[3] if key else None, self.killers.get(ply)
        moves.sort(key=lambda m: -(1e9 if m == first else 900 if m == killer and board[m[1]] == '.' else self._guess(board, m)))
        chosen, began = None, low
        for move in moves:
            worth = -self._search_after(board, move, red, depth - 1, -high, -low, total, ply + 1)
            if worth > best:
                best, chosen = worth, move
                low = max(low, worth)
                if low >= high:
                    if board[move[1]] == '.':
                        self.killers[ply] = move
                    break
        if key:
            self.table[key] = depth, best, 1 if best >= high else 0 if best > began else -1, chosen
        return best
