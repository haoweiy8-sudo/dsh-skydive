"""Hiragana and katakana, put right after the recognition of Windows.

Windows reads Japanese signs one by one and mixes up those that differ only a little: small and large ones (ょ/よ), those with
two dots, a ring or nothing (ボ/ポ/ホ), and katakana that look like Chinese signs (ー/一, エ/工, ロ/口). Three things tell them apart:
their place and size in the line, their shape compared with the Japanese fonts of this computer, and their neighbours.
"""
from collections import Counter
from functools import lru_cache
import re
import statistics
import unicodedata

FONTS = ('YuGothR.ttc', 'YuGothM.ttc', 'meiryo.ttc', 'msgothic.ttc', 'BIZ-UDGothicR.ttc', 'yumin.ttf', 'msmincho.ttc', 'BIZ-UDMinchoM.ttc',
         'UDDigiKyokashoN-R.ttc', 'YuGothB.ttc', 'meiryob.ttc')
WITHOUT = frozenset()  # fonts that a test leaves out, so that a page is not compared with its own font
SIDE = 24

HIRAGANA, KATAKANA = re.compile('[\u3041-\u3096]'), re.compile('[\u30a1-\u30faー]')
KANA = re.compile('[\u3041-\u3096\u30a1-\u30faー]')
_LARGE = dict(zip('ぁぃぅぇぉっゃゅょゎァィゥェォッャュョヮ', 'あいうえおつやゆよわアイウエオツヤユヨワ'))
_SMALL = {large: small for small, large in _LARGE.items()}
_VOICED = ('かが', 'きぎ', 'くぐ', 'けげ', 'こご', 'さざ', 'しじ', 'すず', 'せぜ', 'そぞ', 'ただ', 'ちぢ', 'つづ', 'てで', 'とど', 'はばぱ', 'ひびぴ', 'ふぶぷ', 'へべぺ', 'ほぼぽ')
_ALIKE = ('ルレ', 'シツンソ', 'ンソノ', 'クタワケ', 'ウワフラ', 'コユエ', 'アマヤ', 'チテ', 'ナメ', 'スヌ', 'るろ', 'ねれわ', 'はほ', 'きさ', 'めぬ', 'まほ', 'りい', 'セサ')
# katakana <- Chinese signs of the same shape
_TWINS = {'一': 'ー', '-': 'ー', '—': 'ー', '―': 'ー', '二': 'ニ', '八': 'ハ', '力': 'カ', '口': 'ロ', '囗': 'ロ', '工': 'エ', '卜': 'ト', '夕': 'タ', '三': 'ミ', '千': 'チ',
          '才': 'オ', '丿': 'ノ', '亻': 'イ', '冫': 'ン', '/': 'ノ', '了': 'ア', '川': 'リ', '廾': 'サ', '匕': 'ヒ', '乂': 'メ', '厶': 'ム'}
_SURE_TWINS = frozenset('丿亻冫卜囗廾厶乂')  # signs that no Japanese text has by itself
# after a number these count something: 二ページ, 三セット
_COUNTED = re.compile(r'(?:ページ|グループ|パターン|ケース|セット|メートル|キロ|グラム|リットル|ドル|ユーロ|パック|センチ|ミリ|トン|ポイント|パーセント|ダース|クラス|チーム|シート|ロット|フロア|ステップ|カ|ヶ|ケ|コ|箇|つ)')
_HALF = re.compile('[\uff61-\uff9f]+')


def _families():
    out = {}
    for group in (*_VOICED, *(''.join(chr(ord(c) + 0x60) for c in g) for g in _VOICED), *_ALIKE):
        for c in group:
            out.setdefault(c, set()).update(group)
    out.setdefault('ウ', set()).update('ウヴ')
    out['ヴ'] = set('ウヴ')
    return out


FAMILIES = _families()
_MARKS = {c: g for h in _VOICED if h not in ('しじ', 'てで') for g in (h, ''.join(chr(ord(c) + 0x60) for c in h)) for c in g}


_EVERY = [chr(c) for r in ((0x3042, 0x3094), (0x30a2, 0x30f4)) for c in range(*r) if chr(c) not in _LARGE and chr(c) not in 'へべぺヘベペ']


class Shapes:
    """How the kana look in the fonts of this computer."""

    def __init__(self):
        self.fonts = [f for f in FONTS if f not in WITHOUT and self._font(f)]

    @staticmethod
    @lru_cache(32)
    def _font(name):
        from PIL import ImageFont
        try:
            return ImageFont.truetype('C:/Windows/Fonts/' + name, 64)
        except OSError:
            return None

    @staticmethod
    @lru_cache(8192)
    def drawn(font, sign):
        """(picture as numbers, top, bottom, width) of a sign; the places as parts of the height of the font's square."""
        import numpy
        from PIL import Image, ImageDraw
        sheet = Image.new('L', (128, 128), 255)
        ImageDraw.Draw(sheet).text((32, 24), sign, font=Shapes._font(font), fill=0)
        found = fingerprint(255 - numpy.asarray(sheet, float), (0, 0, 128, 128))
        if found is None:
            return None
        shape, (left, top, right, bottom), corner = found
        return shape, top / 64, bottom / 64, (right - left) / 64, corner

    def likeness(self, cut, sign, corner=0.0):
        """How well a picture fits a sign, 0 to 1, in the font that fits best. `corner` is the weight of the upper right part,
        where the two dots or the ring stand."""
        import numpy
        best = 0.0
        for font in self.fonts:
            known = self.drawn(font, sign)
            if known is not None:
                own = float(numpy.dot(cut[0], known[0]))
                best = max(best, own if not corner else (1 - corner) * own + corner * float(numpy.dot(cut[2], known[4])))
        return best

    @lru_cache(512)
    def place(self, sign):
        """(top, bottom, width) of a sign, the middle of all fonts."""
        known = [k for f in self.fonts if (k := self.drawn(f, sign))]
        return tuple(statistics.median(k[i] for k in known) for i in (1, 2, 3)) if known else None


_shapes = None


def shapes():
    global _shapes
    if _shapes is None or _shapes.without != WITHOUT:
        _shapes = Shapes()
        _shapes.without = WITHOUT
    return _shapes


def fingerprint(ink, box):
    """(the writing in a box as a normed row of numbers, its own exact box), or None when the box is empty."""
    import numpy
    from PIL import Image
    left, top, right, bottom = (max(0, int(round(v))) for v in box)
    part = ink[top:bottom, left:right]
    if part.size == 0 or part.max() < 60:
        return None
    dark = part > .45 * part.max()
    rows, columns = numpy.flatnonzero(dark.any(axis=1)), numpy.flatnonzero(dark.any(axis=0))
    y0, y1, x0, x1 = rows[0], rows[-1] + 1, columns[0], columns[-1] + 1
    small = Image.fromarray(part[y0:y1, x0:x1].clip(0, 255).astype('uint8')).resize((SIDE, SIDE), Image.BILINEAR)
    flat = numpy.asarray(small, float)
    # a little blur, so that thin and thick strokes at the same place still meet
    flat = (flat + numpy.roll(flat, 1, 0) + numpy.roll(flat, -1, 0) + numpy.roll(flat, 1, 1) + numpy.roll(flat, -1, 1)).ravel()
    flat = flat - flat.mean()
    size = float(numpy.linalg.norm(flat))
    if not size:
        return None
    wide, high = x1 - x0, y1 - y0
    edge = Image.fromarray(part[y0:y0 + max(2, round(.42 * high)), x0 + min(wide - 2, round(.58 * wide)):x1].clip(0, 255).astype('uint8')) if wide > 3 and high > 3 else None
    corner = numpy.zeros(256) if edge is None else numpy.asarray(edge.resize((16, 16), Image.BILINEAR), float).ravel()
    corner = corner - corner.mean()
    return flat / size, (left + x0, top + y0, left + x1, top + y1), corner / (float(numpy.linalg.norm(corner)) or 1)


def rows_of(words):
    """The words as lines, each from left to right."""
    rows = []
    high = statistics.median([w[3] for w in words]) if words else 1
    for word in sorted(words, key=lambda w: w[1] + w[3] / 2):
        middle = word[1] + word[3] / 2
        near = [row for row in rows if abs(_height_at(row, word[0]) - middle) < .55 * high]
        if near:
            min(near, key=lambda row: abs(_height_at(row, word[0]) - middle)).append(word)
        else:
            rows.append([word])
    for row in rows:
        row.sort(key=lambda w: w[0])
    return rows


def _height_at(row, x):
    near = sorted(row, key=lambda w: abs(w[0] - x))[:3]
    return statistics.median(w[1] + w[3] / 2 for w in near)


def pieces(words):
    """Words of several signs cut into single ones, half-width kana made full."""
    out = []
    for x, y, w, h, text, *rest in words:
        text = _HALF.sub(lambda m: unicodedata.normalize('NFKC', m[0]), text)
        if len(text) > 1 and KANA.search(text) and not re.search(r'[A-Za-z0-9]', text):
            each = w / len(text)
            out += [(x + n * each, y, each, h, c, *rest) for n, c in enumerate(text)]
        else:
            out.append((x, y, w, h, text, *rest))
    return out


def _ringed(words):
    """Words without the rings that belong to the upper right corner of a kana; such a ring would count as a row of its own."""
    rings = [w for w in words if w[4] in '。゜°゛"']
    if not rings:
        return words
    out, taken = [], set()
    for word in words:
        x, y, w, h = word[:4]
        if KANA.match(word[4]):
            for n, ring in enumerate(rings):
                cx, cy = ring[0] + ring[2] / 2, ring[1] + ring[3] / 2
                if n not in taken and ring[3] < .5 * h and x + .4 * w < cx < x + 1.15 * w and y - .2 * h < cy < y + .5 * h:
                    taken.add(n)
                    top, right = min(y, ring[1]), max(x + w, ring[0] + ring[2])
                    word = (x, top, right - x, y + h - top, *word[4:])
                    break
        out.append(word)
    gone = {id(rings[n]) for n in taken}
    return [w for w in out if id(w) not in gone]


def together(words):
    """ノレ and 丿レ are one ル that was cut in two, and ヒ。 is ピ when the ring stands high."""
    out = []
    for row in rows_of(_ringed(words)):
        n = 0
        while n < len(row):
            word = row[n]
            after = row[n + 1] if n + 1 < len(row) else None
            em = statistics.median(w[3] for w in row[max(0, n - 6):n + 7] if w[4] not in 'ー一-、。・') if any(w[4] not in 'ー一-、。・' for w in row[max(0, n - 6):n + 7]) else word[3]
            if after and word[4] in 'ノ丿/' and after[4] in 'レし' and word[2] < .55 * em and after[0] + after[2] - word[0] < 1.3 * em:
                top, bottom = min(word[1], after[1]), max(word[1] + word[3], after[1] + after[3])
                out.append((word[0], top, after[0] + after[2] - word[0], bottom - top, 'ル', *word[5:]))
                n += 2
                continue
            if after and KANA.match(word[4]) and after[4] in '。゜°゛"' and after[1] + after[3] / 2 < word[1] + .5 * word[3] and after[0] < word[0] + word[2] + .1 * em:
                word = (word[0], min(word[1], after[1]), max(word[0] + word[2], after[0] + after[2]) - word[0], word[1] + word[3] - min(word[1], after[1]), *word[4:])
                n += 1
            out.append(word)
            n += 1
    return out


def vote(readings):
    """One reading out of several of the same page: what most of them say at each place."""
    readings = [together(pieces(r)) for r in readings if r]
    if len(readings) < 2:
        return readings[0] if readings else []
    first, others = readings[0], readings[1:]
    index = []
    for other in others:
        table = {}
        for word in other:
            table.setdefault(int((word[1] + word[3] / 2) // 40), []).append(word)
        index.append(table)

    def at(table, x, y, w, h):
        row = int((y + h / 2) // 40)
        return [o for r in range(row - 1 - int(h // 40), row + 2 + int(h // 40)) for o in table.get(r, ())
                if x - .15 * h <= o[0] + o[2] / 2 <= x + w + .15 * h and y - .3 * h <= o[1] + o[3] / 2 <= y + 1.3 * h]
    out = []
    for word in first:
        said = [word[4]]
        for table in index:
            found = at(table, *word[:4])
            if len(found) == 1:
                said.append(found[0][4])
        best, count = Counter(said).most_common(1)[0]
        out.append((*word[:4], best if count > said.count(word[4]) else word[4], *word[5:]))
    taken = {}
    for word in out:
        taken.setdefault(int((word[1] + word[3] / 2) // 40), []).append(word)
    for n, other in enumerate(others):  # a sign that the first one has lost and two others have
        for word in other:
            x, y, w, h, text = word[:5]
            row = int((y + h / 2) // 40)
            if not KANA.search(text) and not re.search('[\u3400-\u9fff]', text):
                continue
            if any(o[0] < x + .7 * w and x + .3 * w < o[0] + o[2] and o[1] < y + 1.2 * h and y - .2 * h < o[1] + o[3]
                   for r in range(row - 2, row + 3) for o in taken.get(r, ())):
                continue
            if sum(any(o[4] == text for o in at(table, x, y, w, h)) for m, table in enumerate(index) if m != n):
                out.append(word)
                taken.setdefault(row, []).append(word)
    return out


def settle(words, page, scale=1.0):
    """The same words with the kana put right. `page` is the grey picture they were read from and `scale` how much larger
    their places are than the picture."""
    import numpy
    known, ink = shapes(), 255.0 - numpy.asarray(page, float)
    words = together(pieces(words))
    if belief(words, page, scale) < .7:  # the places do not belong to this picture
        ink = numpy.zeros((2, 2))
    out = []
    for row in rows_of(words):
        row = _whole(known, ink, row, scale)
        texts = _neighbours(row)
        cut, exact = [], []
        for word, sign in zip(row, texts):
            box = None
            if len(sign) == 1 and KANA.match(sign) and sign != 'ー':
                x, y, w, h = (v / scale for v in word[:4])
                box = fingerprint(ink, (x - 1, y - 1, x + w + 1, y + h + 1))
            cut.append(box)
            exact.append(box[1] if box else None)
        for n, sign in enumerate(texts):
            if cut[n] and sign in FAMILIES:
                texts[n] = _by_shape(known, cut[n], sign)
        for n, sign in enumerate(texts):
            if cut[n] and (sign in _LARGE or sign in _SMALL):
                texts[n] = _by_size(known, texts, exact, n)
        texts = _neighbours([(*w[:4], t) for w, t in zip(row, texts)])
        out += [(*w[:4], t, *w[5:]) for w, t in zip(row, texts)]
    return out


def _whole(known, ink, row, scale):
    """The row with every ル that was cut in two made whole again, when the two parts together look like one."""
    out, n = [], 0
    while n < len(row):
        word, after = row[n], row[n + 1] if n + 1 < len(row) else None
        if after and word[4] in ('ノ', '丿', '/', 'イ', 'り', 'リ') and after[4] in ('レ', 'し', 'い', 'L', '《', 'く') and after[0] - word[0] - word[2] < .5 * after[3]:
            top, bottom, right = min(word[1], after[1]), max(word[1] + word[3], after[1] + after[3]), after[0] + after[2]
            cut = fingerprint(ink, [v / scale for v in (word[0] - scale, top - scale, right + scale, bottom + scale)])
            if cut and known.likeness(cut, 'ル') > .8 and right - word[0] < 1.6 * (bottom - top):
                out.append((word[0], top, right - word[0], bottom - top, 'ル', *word[5:]))
                n += 2
                continue
        out.append(word)
        n += 1
    return out


def guess(page, box):
    """The kana that a single sign looks like, or '' when it is not clear."""
    import numpy
    cut = fingerprint(255.0 - numpy.asarray(page, float), box)
    if not cut:
        return ''
    known = shapes()
    marks = sorted(((known.likeness(cut, c), c) for c in _EVERY), reverse=True)
    return marks[0][1] if marks[0][0] > .85 and marks[0][0] > marks[1][0] + .04 else ''


def plain_form(sign):
    """The sign without its dots or its ring: ホ for ボ and ポ."""
    return unicodedata.normalize('NFD', sign)[0]


def _by_shape(known, cut, sign):
    """The member of a family of similar signs that the picture fits best. The recognition keeps the benefit of the doubt."""
    fits = {c: known.likeness(cut, c) for c in FAMILIES[sign]}
    best = max(fits, key=fits.get)
    same = plain_form(best) == plain_form(sign)  # only the dots differ
    if best != sign and fits[best] > fits[sign] + (.035 if same else .09) and fits[best] > .6:
        sign = best
    marks = _MARKS.get(sign)
    if marks:  # the same sign with two dots, with a ring or with nothing
        fits = {c: known.likeness(cut, c, .5) for c in marks}
        best = max(fits, key=fits.get)
        if fits[best] > fits[sign] + .02:
            sign = best
    return sign


def _by_size(known, texts, exact, n):
    """Small or large, by where the sign stands between its neighbours."""
    sign, box = texts[n], exact[n]
    small = sign if sign in _LARGE else _SMALL[sign]
    large = _LARGE[small]
    lines = []  # (measured, expected) edges of neighbours whose size is beyond doubt
    for m in sorted(range(max(0, n - 7), min(len(texts), n + 8)), key=lambda m: abs(m - n)):
        other = texts[m]
        if m == n or not exact[m] or other in _LARGE or other in _SMALL or other == 'ー' or len(lines) >= 12:
            continue
        place = known.place(other)
        if place:
            lines += [(exact[m][1], place[0]), (exact[m][3], place[1])]
    a, b = known.place(small), known.place(large)
    if not a or not b:
        return sign
    high = box[3] - box[1]
    if len(lines) >= 4:
        # measured = start + size * expected
        mean = lambda v: sum(v) / len(v)
        my, mx = mean([m for m, _ in lines]), mean([e for _, e in lines])
        spread = sum((e - mx) ** 2 for _, e in lines)
        size = sum((m - my) * (e - mx) for m, e in lines) / spread if spread > .01 else 0
        if size > 4:
            start = my - size * mx
            top, tall, wide = (box[1] - start) / size, high / size, (box[2] - box[0]) / size
            far = lambda p: abs(top - p[0]) + abs(tall - (p[1] - p[0])) + .7 * abs(wide - p[2])
            doubt = .1 if sign == small else 0  # a small sign is seldom read where a large one stands
            return small if far(a) < far(b) + doubt else large
    # alone, or beside other small signs: what may stand there
    before = texts[n - 1] if n else ''
    if large in 'やゆよヤユヨ':
        return small if before and before in 'きしちにひみりぎじぢびぴキシチニヒミリギジヂビピ' and sign == small else sign
    return sign


_ONE = '覧同式階括個部般致定度回台枚件時日月年番歩貫瞬切'  # 一覧, 一式 and so on: the sign for one, not a long vowel


def _neighbours(row):
    """Signs that only their neighbours tell apart: ー and 一, ヘ and へ."""
    texts = [w[4] for w in row]

    def next_to(n, step):
        """The sign beside this one, or '' at the end of a word."""
        m = n + step
        if not 0 <= m < len(row):
            return ''
        a, b = (row[n], row[m]) if step > 0 else (row[m], row[n])
        gap, high = b[0] - a[0] - a[2], max(row[n][3], row[m][3], row[n][2])
        return texts[m][0 if step > 0 else -1] if gap < .8 * high else ''
    for n in range(len(texts)):
        sign = texts[n]
        if sign == 'エ' and next_to(n, 1) in ('業', '事', '場', '程', '具', '芸', '房', '賃', '期'):
            texts[n] = '工'
            continue
        if sign in 'ー一' and next_to(n, -1).isdigit() and next_to(n, 1).isdigit():
            texts[n] = '-'
            continue
        if sign not in _TWINS:
            continue
        before, after = next_to(n, -1), next_to(n, 1)
        meant = _TWINS[sign]
        k_before, k_after = bool(before and KATAKANA.match(before)), bool(after and (KATAKANA.match(after) or after in _TWINS and after != '-'))
        if meant == 'ー' and sign == '一' and after and after in _ONE and not re.search('[ァィゥェォャュョ]$', before or ''):
            continue  # アイテム一覧, サービス一式
        if meant == 'ー':
            # a box as high as its neighbours is the whole cell of the sign and says nothing about its strokes
            wide = row[n][2] > 1.6 * row[n][3] or row[n][3] > .6 * statistics.median(w[3] for w in row)
            if (k_before or before and HIRAGANA.match(before) and k_after) and wide and not (before == 'ー' and re.match('[\u3400-\u9fff]', after or '')):
                texts[n] = meant
        elif sign in _SURE_TWINS and (k_before or k_after or sign == '卜'):
            texts[n] = meant
        elif sign == '/' and not (k_before and k_after):
            continue
        elif k_after and re.match('[ァィゥェォッャュョー]', after):
            texts[n] = meant
        elif k_before and (k_after or not re.match('[\u3400-\u9fff0-9]', after or '')):
            texts[n] = meant
        elif k_after and not re.match('[\u3400-\u9fff0-9]', before or '') and not _COUNTED.match(''.join(texts[n + 1:n + 8])):
            texts[n] = meant
    for n in range(len(texts)):
        sign = texts[n]
        if sign not in 'へべぺヘベペりリ' or len(sign) != 1:
            continue
        before, after = next_to(n, -1), next_to(n, 1)
        k_before, k_after = bool(before and KATAKANA.match(before)), bool(after and KATAKANA.match(after))
        h_before, h_after = bool(before and HIRAGANA.match(before)), bool(after and HIRAGANA.match(after))
        if sign in 'へヘ':
            katakana = k_after or k_before and sign == 'ヘ' and not after
        else:
            katakana = (k_before or k_after) and not (h_before or h_after and not k_before) or (not (h_before or h_after) and HIRAGANA.match(sign) is None)
        one, two = 'へべぺり', 'ヘベペリ'
        at = (one if sign in one else two).index(sign)
        texts[n] = (two if katakana else one)[at]
    return texts


def runs(words):
    """Single signs that stand close behind each other as one word. Two columns whose lines are not at the same height would
    otherwise lend each other a sign."""
    signs, out = [], []
    for word in words:
        text = word[4]
        (signs if len(text) <= 2 and (KANA.search(text) or re.match('[\u3400-\u9fff。、・「」()（）々〆]', text)) else out).append(word)
    usual = statistics.median([w[3] for w in signs]) if signs else 1
    open_runs = []  # [words, top and bottom of the line]
    others = list(out)  # figures: 8月23日 is not one word
    for word in sorted(signs, key=lambda w: w[0]):
        x, y, w, h = word[:4]
        middle, best = y + h / 2, None
        for run in open_runs:
            last = run[0][-1]
            gap = x - last[0] - last[2]
            if -.4 * usual < gap < .7 * usual and run[1] < middle < run[2] and not any(
                    last[0] + .5 * last[2] < o[0] + o[2] / 2 < x + .5 * w and run[1] < o[1] + o[3] / 2 < run[2] for o in others):
                far = abs((run[1] + run[2]) / 2 - middle)
                if best is None or far < best[0]:
                    best = far, run
        if best:
            run = best[1]
            run[0].append(word)
            if h > .6 * usual:
                run[1], run[2] = (run[1] + min(y, middle - .5 * usual)) / 2, (run[2] + max(y + h, middle + .5 * usual)) / 2
        else:
            open_runs.append([[word], min(y, middle - .5 * usual), max(y + h, middle + .5 * usual)])
    for inside, *_ in open_runs:
        tall = [w for w in inside if w[3] > .6 * usual] or inside
        top, bottom = statistics.median(w[1] for w in tall), statistics.median(w[1] + w[3] for w in tall)
        x, right = inside[0][0], max(w[0] + w[2] for w in inside)
        out.append((x, top, right - x, bottom - top, ''.join(w[4] for w in inside), any(len(w) > 5 and w[5] for w in inside), any(len(w) > 6 and w[6] for w in inside)))
    return out


def belief(words, page, scale=1.0):
    """How much the signs look like what they were read as, 0 to 1. A page that lies on its side gives kana too, but they do not
    look like them."""
    import numpy
    known, ink, seen = shapes(), 255.0 - numpy.asarray(page, float), []
    for x, y, w, h, text, *_ in pieces(words):
        if len(text) == 1 and KANA.match(text) and text not in 'ーノへヘ':
            found = fingerprint(ink, (x / scale - 1, y / scale - 1, (x + w) / scale + 1, (y + h) / scale + 1))
            if found:
                seen.append(known.likeness(found, text))
        if len(seen) >= 60:
            break
    return statistics.median(seen) if len(seen) >= 4 else 0.0


def shares(words):
    """(number of kana, their part of all Japanese and Chinese signs)"""
    text = ''.join(w[4] for w in words)
    kana = len(KANA.findall(text))
    return kana, kana / max(1, kana + len(re.findall('[\u3400-\u9fff]', text)))
