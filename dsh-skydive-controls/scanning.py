"""The words in pictures and scanned pages, read with the recognition that Windows brings along. Nothing leaves this computer.

Recognition misreads now and then, and a wrong digit looks like a right one. So every page is read four times: for Chinese,
which knows the words, and for English, which is far better with digits, each in two sizes. A figure on which the readings do
not agree is marked as unsure. The page comes back as rows of cells, like it is laid out.
"""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import math
import os
from pathlib import Path
import re
import statistics
import subprocess
import tempfile
import time

from com import OfficeError
import kana

PICTURES = frozenset('.png .jpg .jpeg .bmp .gif .tif .tiff .webp'.split())
SCRIPT = Path(__file__).with_name('ocr.ps1')
MOST_PAGES = 30  # of one file
GROUP = 10  # files that are read side by side
UNSURE = '〔?〕'
COARSE = 11  # dots: height of a line of writing below which digits are guessed
_CJK = re.compile(r'[\u3040-\u30ff\u3400-\u9fff]')
_SIGNS = str.maketrans({'．': '.', '。': '.', '·': '.', '，': ',', '、': ',', '：': ':', '％': '%', '－': '-', '—': '-', '￥': '¥', '（': '(', '）': ')'})
_LETTERS = str.maketrans('OoQDlI|iSBZ', '00001111582')
_NUMERIC = re.compile(r'\(?-?[¥$€]?\s*-?\(?[\dOoQDlI|iSBZ][\dOoQDlI|iSBZ\s,.]*%?\)?')
_cache = {}  # (path, size, time) -> pages
_DRAWERS = ThreadPoolExecutor(4, 'skydive-draw')


@dataclass
class Cell:
    text: str
    left: float
    top: float
    right: float
    bottom: float
    unsure: bool = False
    shaky: bool = False  # the two Chinese readings differ in the words


@dataclass
class Page:
    rows: list = field(default_factory=list)  # lists of cells
    layer: bool = False  # the file has text of its own, against which the figures were compared
    unread: int = 0  # places with something like writing on them that no reading knew
    coarse: bool = False  # so few dots for a letter that even readings that agree may be wrong

    def lines(self, mark=True):
        return ['  |  '.join(c.text + (UNSURE if mark and c.unsure else '') for c in row) for row in self.rows]


def clean_figure(text):
    """(the text with a figure written properly, whether letters had to be taken for digits)"""
    plain = text.translate(_SIGNS).strip()
    if not _NUMERIC.fullmatch(plain) or sum(c.isdigit() for c in plain) * 2 < len(re.sub(r'[\s,.¥%()-]', '', plain)):
        return text, False
    letters = bool(re.search(r'[A-Za-z|]', plain))
    plain = re.sub(r'\s+', '', plain.translate(_LETTERS))
    if re.fullmatch(r'\D*\d{1,3}(?:[,.]\d{3})+[,.]\d{2}\D*', plain):  # 1.234.50, a comma read as a point
        whole = plain[:re.search(r'[,.]\d{2}\D*$', plain).start()]
        plain = whole.replace('.', ',') + '.' + plain[len(whole) + 1:]
    return plain, letters


def digits(text):
    return re.sub(r'\D', '', text)


_FIGURE = re.compile(r'(?P<sign>[¥Y#V*]?-?)(?P<number>\d(?:[\d.,]*\d)?)(?P<rest>%?)')
_CODE = re.compile(r'(?![YV]\d)[A-Z][A-Za-z]{0,3}-?\d[\d-]{5,}')
_DATED = re.compile(r'[年月日号時时分第页頁]')


def _figures(words):
    """The figures among the words of an English reading: (x, y, width, height, text). Signs around them are left out."""
    out = []
    for x, y, w, h, text, *_ in words:
        text = re.sub(r"(?<=\d)[′'’‘´`](?=\d{3})", ',', text.translate(_SIGNS))
        if _CODE.fullmatch(text) and .3 * h < w / len(text) < .85 * h:  # INV-20260001, T1234567890123
            out.append((x, y, w, h, text))
            continue
        if re.fullmatch(r'\D?[\doOlI|,.]+%?', text) and len(digits(text)) >= 2:
            text = text[0] + text[1:].translate(_LETTERS)  # 1000.oo
        if not re.search(r'\d', text) or len(re.sub(r'[\d.,%¥()-]', '', text)) > max(6, len(digits(text))):
            continue
        each = w / len(text)
        for m in _FIGURE.finditer(text):
            if len(m[0]) < len(text) - 2 and len(digits(m[0])) < 4:
                continue  # a digit inside of something else
            sign = m['sign'].replace('Y', '¥').replace('#', '¥').replace('V', '¥').replace('*', '¥')
            wide = len(m[0]) * each
            if .3 * h < each < .85 * h:
                out.append((x + m.start() * each, y, wide, h, sign + m['number'] + m['rest']))
    return out


def _there(box, words):
    """The words whose middle lies in a box."""
    x, y, w, h = box
    return [o for o in words if x - .15 * h <= o[0] + o[2] / 2 <= x + w + .15 * h and y - .2 * h <= o[1] + o[3] / 2 <= y + 1.2 * h]


def _joined(words):
    return ''.join(o[4] for o in sorted(words, key=lambda o: o[0])).translate(_SIGNS)


def fuse(chinese, again, english, more):
    """One reading out of four: words from the Chinese ones, figures from the English ones. The sixth part of a word says
    whether its digits are unsure."""
    first, second = _figures(english), _figures(more)
    found, taken = [], set()
    for lead, rest in ((first, second), (second, ())):
        for x, y, w, h, text in lead:
            box = x, y, w, h
            if any(_there(box, [f]) or _there(f[:4], [(*box, '')]) for f in found):
                continue
            under = _there(box, chinese)
            written = _joined(under)
            if _DATED.search(written) or len(digits(text)) < 3 and (under and not re.search(r'\d', written) or not under and not text.endswith('%')):
                continue
            if len(kana.KANA.findall(written)) > len(digits(written)):
                continue  # プデ looks like 703 to the English reading
            theirs = [_joined(_there(box, rest))] if _there(box, rest) else []
            votes = [digits(v) for v in (*theirs, written, _joined(_there(box, again)))]
            mine = digits(text)
            same = sum(v == mine for v in votes)
            others = [v for v in votes if v != mine]
            # another figure that two readings agree on is better than one that stands alone
            if not same and len(others) > 1 and len(set(others)) == 1 and others[0]:
                text = next((v for v in (*theirs, written, _joined(_there(box, again))) if digits(v) == others[0]), text)
                same = 0
            point = [f for f in theirs if digits(f) == mine and f != text]
            if point and re.search(r'\.\d\d$', point[0]) and not re.search(r'\.\d\d$', text):
                text = point[0]
            unsure = not same or bool(theirs) and digits(theirs[0]) != mine
            if _CODE.fullmatch(text):  # the letters before a number count too
                letters = [re.match(r'[A-Za-z]*', v)[0] for v in (text, *theirs, written, _joined(_there(box, again))) if digits(v) == mine]
                usual = Counter(v.upper() for v in letters or ['']).most_common(1)[0]
                unsure |= usual[1] < 2 or len(theirs) == 1 and usual[1] == 2 and len(letters) > 3
                text = next((v for v in letters if v.upper() == usual[0]), '') + text[re.match(r'[A-Za-z]*', text).end():]
            found.append((x, y, w, h, text, unsure))
            taken.update(id(o) for o in under)
    out = list(found)
    for word in chinese:
        if id(word) in taken:
            continue
        beside = _joined(_there(word[:4], again))
        unsure = bool(re.search(r'\d', word[4])) and digits(beside) != digits(word[4])
        shaky = bool(_CJK.search(word[4])) and word[4] not in beside
        out.append((*word[:5], unsure, shaky))
    for word in again:  # one size loses a word now and then that the other one has
        x, y, w, h, text = word[:5]
        if _CJK.search(text) and not any(o[0] < x + w and x < o[0] + o[2] and o[1] < y + .7 * h and y + .3 * h < o[1] + o[3] for o in out):
            out.append((x, y, w, h, text, bool(re.search(r'\d', text)), True))
    return out


def _tilt(words):
    """By how much the lines of a page rise, from where the words stand."""
    if len(words) < 12:
        return 0.0
    high = statistics.median(w[3] for w in words) or 1
    spots = [(w[0] + w[2] / 2, w[1] + w[3] / 2) for w in words if w[3] > .5 * high]

    def sharp(degrees):
        slope, seen = math.tan(math.radians(degrees)), {}
        for x, y in spots:
            at = round((y - x * slope) / (high * .3))
            seen[at] = seen.get(at, 0) + 1
        return sum(n * n for n in seen.values())
    rough = max((n / 2 for n in range(-20, 21)), key=lambda d: (sharp(d), -abs(d)))
    return max((rough + n / 10 for n in range(-5, 6)), key=lambda d: (sharp(d), -abs(d)))


def layout(words):
    """Rows of cells from the words with their places."""
    words = [w for w in words if w[4].strip()]
    if not words:
        return []
    slope = math.tan(math.radians(_tilt(words)))
    words = [(w[0], w[1] - (w[0] + w[2] / 2) * slope, *w[2:5], len(w) > 5 and w[5], len(w) > 6 and w[6]) for w in words]
    usual = statistics.median(w[3] for w in words)
    rows = []  # [top, bottom, words]
    for word in sorted(words, key=lambda w: (w[3] < .55 * usual, w[1] + w[3] / 2)):
        x, y, w, h, *_ = word
        best, share = None, 0
        for row in rows:
            common = (min(row[1], y + h) - max(row[0], y)) / max(1, min(h, row[1] - row[0]))
            if common > share:
                best, share = row, common
        small = h < .55 * usual
        if best and share > (.3 if small else .5):
            best[2].append(word)
            if not small:
                n = len(best[2])
                best[0], best[1] = best[0] + (y - best[0]) / n, best[1] + (y + h - best[1]) / n
        else:
            rows.append([y, y + h, [word]])
    out = []
    for top, bottom, inside in sorted(rows, key=lambda r: r[0]):
        inside.sort(key=lambda w: w[0])
        high = statistics.median([w[3] for w in inside if w[3] >= .55 * usual] or [usual])
        cells = []
        for x, y, w, h, text, unsure, shaky in inside:
            last = cells[-1] if cells else None
            gap = x - last.right if last else 0
            if last and gap <= 1.1 * high:
                figure = last.text[-1:].translate(_SIGNS) in '0123456789.,¥' and text[:1].translate(_SIGNS) in '0123456789.,%'
                latin = not _CJK.search(last.text[-1:] + text[:1]) and re.match(r'\w', text)
                last.text += (' ' if latin and not figure and gap > .18 * high else '') + text
                last.right, last.top, last.bottom = max(last.right, x + w), min(last.top, y), max(last.bottom, y + h)
                last.unsure |= unsure
                last.shaky |= shaky
            else:
                cells.append(Cell(text, x, y, x + w, y + h, unsure, shaky))
        for cell in cells:
            fixed, letters = clean_figure(cell.text)
            # a comma before the last two digits is a decimal point
            cell.text = re.sub(r'(?<=\d)\s?[,，、．。]\s?(?=\d\d(?!\d))', '.', fixed) if re.search(r'\d', fixed) else fixed
            cell.unsure |= letters
        out.append(cells)
    return out


_SIMPLE = frozenset('门发车东书这们时说对长马见贝开关问间单价额项业务员农历买卖张级红细给结线组织经纪约纸统销钱铁银错锁镇页预题风飞饭馆验鱼鸟龙齐为义乐习乡')


def _simplified(words):
    """Whether a page has signs that are only written in simplified Chinese."""
    return sum(c in _SIMPLE for w in words for c in w[4]) >= 2


_SPLINTERS = re.compile('[亻冫丿亍礻匕厶卜囗廾彐乂氵歹仂兯朩讠扒朰乇℃]')  # what the Chinese recognition makes of katakana


_JAPANESE_WORDS = re.compile('株式会社|有限会社|合同会社|御中|請求|登録番|消費税|発行日|支払|領収|納品|見積')


def _maybe_japanese(words):
    text = ''.join(w[4] for w in words)
    splinters = len(_SPLINTERS.findall(text))
    return len(words) > 5 and (bool(_JAPANESE_WORDS.search(text)) or splinters > max(3, .04 * len(text)) or not _simplified(words))


def _japanese(words, page, scale):
    """Whether a page that was read in Japanese is a Japanese one. Kana alone prove little, a page that is turned looks full of
    them. They have to look like what they were read as."""
    count, share = kana.shares(words)
    return count >= 6 and share > .08 and kana.belief(words, page, scale) > .75


def _shared(jobs, check, limit):
    """Hand jobs to Windows, several at the same time."""
    several = min(max(2, min(6, (os.cpu_count() or 4) // 2)), 1 + len(jobs) // 6)
    if several == 1:
        return _run(jobs, check, limit)
    with ThreadPoolExecutor(several) as pool:
        parts = list(pool.map(lambda n: _run(jobs[n::several], check, limit), range(several)))
    out = [None] * len(jobs)
    for n, part in enumerate(parts):
        out[n::several] = part
    return out


class Reading(list):
    """The words of a picture. Windows straightens a page that is tilted; the places belong to the straight one."""
    angle = 0.0


def _turned(words, angle, middle):
    """The words of a reading with their places turned by an angle around the middle of the page."""
    if abs(angle) < .05:
        return words
    c, s, (mx, my) = math.cos(math.radians(angle)), math.sin(math.radians(angle)), middle
    out = []
    for x, y, w, h, text in words:
        dx, dy = x + w / 2 - mx, y + h / 2 - my
        out.append((mx + dx * c - dy * s - w / 2, my + dx * s + dy * c - h / 2, w, h, text))
    return out


def _run(jobs, check, limit):
    """Hand jobs to Windows. Returns for each what it answered: a list of words, a number of pages, or an error text."""
    with tempfile.TemporaryDirectory(prefix='skydive-read-', ignore_cleanup_errors=True) as folder:
        asked, answers = Path(folder) / 'jobs.txt', Path(folder) / 'answers.txt'
        asked.write_text('\n'.join('\t'.join(map(str, job)) for job in jobs) + '\n', 'utf-8')
        process = subprocess.Popen(['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', str(SCRIPT), '-Jobs', str(asked), '-Answers', str(answers)],
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, creationflags=0x08000000)
        end = time.monotonic() + limit
        try:
            while True:
                try:
                    process.wait(.1)
                    break
                except subprocess.TimeoutExpired:
                    check()
                    if time.monotonic() > end:
                        raise OfficeError('The recognition of Windows took too long') from None
        finally:
            if process.poll() is None:
                process.kill()
            process.communicate()
        out = []
        for line in answers.read_text('utf-8').splitlines() if answers.exists() else ():
            part = line.split('\t')
            if part[0] == 'R':
                out.append(Reading())
                out[-1].angle = float(part[1]) if len(part) > 1 else 0.0
            elif part[0] == 'W' and out:
                out[-1].append((*map(float, part[1:5]), '\t'.join(part[5:])))
            elif part[0] == 'P':
                out.append(int(part[1]))
            elif part[0] == 'E':
                out.append(part[1] if len(part) > 1 else 'failed')
    if len(out) != len(jobs):
        raise OfficeError('The recognition of Windows does not work on this computer')
    return out


def _sense(words):
    """How much of what was read looks like writing: whole words and signs, not scattered strokes."""
    return sum(len(t) for *_, t in words if _CJK.search(t) or len(t) > 2)


def _page(source):
    from PIL import Image, ImageOps
    with Image.open(source) as opened:
        page = ImageOps.exif_transpose(opened)
        page = Image.alpha_composite(Image.new('RGBA', page.size, 'white'), page.convert('RGBA')) if page.mode in ('RGBA', 'LA', 'P') else page
        return ImageOps.autocontrast(page.convert('L'), cutoff=(1, 0))


def _scale(page, across):
    factor = max(.2, min(4.0, across / max(page.width * max(.92, min(1, 1.5 * page.height / page.width)), .75 * page.height)))
    return min(factor, 9500 / max(page.size))


def _jobs(page, folder, name, lang):
    """What to read of a page, and the factor of each size against the first one."""
    from PIL import Image
    out, todo, first = [], [], None
    # letters of a page across its long side: two sizes for the words and two for the figures
    for lang, across in ((lang, 1750), (lang, 2250), ('en-GB', 1450), ('en-GB', 2050)):
        factor = _scale(page, across)
        first = first or factor
        path = folder / f'{name}-{lang[:2]}{across}.bmp'
        todo.append(([max(40, round(v * factor)) for v in page.size], path))
        out.append((('read', path, lang), factor / first))
    list(_DRAWERS.map(lambda item: page.resize(item[0], Image.LANCZOS).save(item[1]), todo))
    return out


def _missed(page, words, scale, between=.25):
    """Boxes (left, top, right, bottom) of what looks like writing where nothing was read. The recognition loses short words
    that stand alone, like 合计 or 一月 in a table. `between` is the gap inside of one sign: ミ and ニ have larger ones."""
    import numpy
    ink = numpy.asarray(page) < 140
    high = statistics.median(w[3] for w in words) / scale
    if high < 6 or ink.mean() > .3:
        return []
    ink = ink.copy()
    for x, y, w, h, *_ in words:
        x, y, w, h = (v / scale for v in (x, y, w, h))
        ink[max(0, int(y - .3 * high)):int(y + h + .3 * high), max(0, int(x - .3 * high)):int(x + w + .3 * high)] = False

    def runs(line, gap):
        """[(from, to)] of the marked stretches; smaller gaps are closed."""
        at = numpy.flatnonzero(line)
        if not len(at):
            return []
        cut = numpy.flatnonzero(numpy.diff(at) > gap)
        return list(zip(at[[0, *(cut + 1)]], at[[*cut, -1]] + 1))
    ink[ink.mean(axis=1) > .4] = False  # lines of a table
    ink[:, ink.mean(axis=0) > .4] = False
    out = []
    for top, bottom in runs(ink.any(axis=1), between * high):
        if .4 * high <= bottom - top <= 2.2 * high:
            for left, right in runs(ink[top:bottom].any(axis=0), 1.2 * high):
                inside = ink[top:bottom, left:right]
                tall = runs(inside.any(axis=1), high)
                if tall and tall[-1][1] - tall[0][0] >= .4 * high and right - left >= .4 * high and .06 < inside.mean() < .7:
                    out.append((int(left), int(top), int(right), int(bottom)))
    return out[:60]


def _once_more(missed, ready, folder, langs, check):
    """{name: (words found now, number of places still unread)}. Each place is read as a line that says the same three times:
    what stands alone is overlooked, a line is not."""
    from PIL import Image
    jobs, lines = [], []
    for name, boxes in missed.items():
        page = ready[name][2]
        tall, rows = 44, []
        for left, top, right, bottom in boxes:
            part = page.crop((max(0, left - 2), max(0, top - 2), right + 2, bottom + 2))
            rows.append(part.resize((max(8, round(part.width * tall / part.height)), tall), Image.LANCZOS))
        sheet = Image.new('L', (max(600, max(3 * r.width for r in rows) + 200), 90 * len(rows) + 60), 255)
        for n, row in enumerate(rows):
            for copy in range(3):
                sheet.paste(row, (40 + copy * (row.width + 40), 40 + 90 * n))
        path = folder / f'{name}-again.bmp'
        sheet.save(path)
        jobs.append(('read', path, langs[name]))
        lines.append((name, boxes, rows))
    out = {}
    for (name, boxes, rows), answer in zip(lines, _shared(jobs, check, 60)):
        words, left_over, scale = [], 0, _scale(ready[name][2], 1750)
        for n, (box, row) in enumerate(zip(boxes, rows)):
            copies = ['', '', '']
            for x, y, w, h, text in sorted(answer if isinstance(answer, list) else ()):
                copy = int((x + w / 2 - 20) // (row.width + 40))
                if 0 <= copy < 3 and 20 + 90 * n < y + h / 2 < 110 + 90 * n:
                    copies[copy] += text
            text = max(copies, key=copies.count)
            if re.search(r'\w', text) and copies.count(text) >= 2:
                words.append((*(v * scale for v in (box[0], box[1], box[2] - box[0], box[3] - box[1])), text))
                continue
            sign = kana.guess(ready[name][2], (box[0] - 1, box[1] - 1, box[2] + 1, box[3] + 1)) if langs[name] == 'ja' and box[2] - box[0] < 1.4 * (box[3] - box[1]) else ''
            if sign:
                words.append((*(v * scale for v in (box[0], box[1], box[2] - box[0], box[3] - box[1])), sign))
            else:
                left_over += 1
        out[name] = words, left_over
    return out


def _upright(pages, folder, lang, check):
    """{name: angle} for pages on which hardly anything could be read, but more when they are turned."""
    from PIL import Image
    jobs, asked = [], []
    for name, page in pages.items():
        small = page.resize([max(40, round(v * min(1, 1700 / max(page.size)))) for v in page.size], Image.LANCZOS)
        for angle in (90, 180, 270):
            path = folder / f'{name}-turn{angle}.bmp'
            small.rotate(angle, expand=True, fillcolor=255).save(path)
            jobs.append(('read', path, lang))
            asked.append((name, angle))
    best = {}
    for (name, angle), answer in zip(asked, _shared(jobs, check, 90)):
        score = _sense(answer) if isinstance(answer, list) else 0
        if score > best.get(name, (0, 0))[0]:
            best[name] = score, angle
    return best


def read(paths, check=lambda: None, lang=None, limit=140.0, layers=None):
    """{path: list of Page, or an error text}. Files that did not fit into the time are missing from the answer.

    `layers` holds the text that a file has itself ({path: [text of each page]}); figures are then compared with that."""
    out, begun, layers = {}, time.monotonic(), layers or {}
    stamps = {p: (str(p).lower(), p.stat().st_size, p.stat().st_mtime_ns, bool(layers.get(p))) for p in map(Path, paths)}
    waiting = []
    for path in stamps:
        if stamps[path] in _cache:
            out[path] = _cache[stamps[path]]
        else:
            waiting.append(path)
    for start in range(0, len(waiting), GROUP):
        if time.monotonic() - begun > limit * .75:
            break
        for path, pages in _read(waiting[start:start + GROUP], check, lang or 'zh-Hans-CN', lang is None, layers).items():
            out[path] = pages
            if isinstance(pages, list):
                _cache[stamps[path]] = pages
                while len(_cache) > 400:
                    _cache.pop(next(iter(_cache)))
    return out


def _read(paths, check, lang, find_out, layers):
    from PIL import Image
    out, sheets = {}, []  # sheets: (path, number, source)
    with tempfile.TemporaryDirectory(prefix='skydive-read-', ignore_cleanup_errors=True) as place:
        folder = Path(place)
        for path in paths:
            if path.suffix.lower() in PICTURES:
                sheets.append((path, 0, path))
        papers = [p for p in paths if p.suffix.lower() == '.pdf']
        if papers:
            told = _shared([('draw', p, 1, 2000, folder / f'd{n}-1.png') for n, p in enumerate(papers)], check, 90)
            more = [(n, p, i) for n, (p, count) in enumerate(zip(papers, told)) if isinstance(count, int) for i in range(2, min(count, MOST_PAGES) + 1)]
            if more:
                _shared([('draw', p, i, 2000, folder / f'd{n}-{i}.png') for n, p, i in more], check, 120)
            for n, (p, count) in enumerate(zip(papers, told)):
                if isinstance(count, str):
                    out[p] = f'Windows cannot show this PDF ({count[:80]})'
                else:
                    sheets += [(p, i - 1, folder / f'd{n}-{i}.png') for i in range(1, min(count, MOST_PAGES) + 1)]
        ready = {}  # name: (path, number, page)
        japanese = set()
        if not find_out and lang == 'ja':
            japanese.update(f's{n}' for n in range(len(sheets)))
        for n, (path, number, source) in enumerate(sheets):
            check()
            try:
                ready[f's{n}'] = path, number, _page(source)
            except Exception as error:
                out[path] = f'This picture cannot be opened ({type(error).__name__})'
        if not ready:
            return out

        def readings(names, lang=lang):
            jobs = {name: _jobs(ready[name][2], folder, name, lang) for name in names}
            answers = iter(_shared([job for listed in jobs.values() for job, _ in listed], check, 150))
            out = {}
            for name, listed in jobs.items():
                path, number, page = ready[name]
                got, scale = list(zip(listed, answers)), _scale(page, 1750)
                angle = next((a.angle for _, a in got if isinstance(a, Reading) and len(a) > 5), 0.0)
                middle = page.width * scale / 2, page.height * scale / 2
                if abs(angle) > .15:
                    ready[name] = path, number, page.rotate(angle, resample=Image.BICUBIC, fillcolor=255)
                out[name] = [a if isinstance(a, str) else _turned([(x / f, y / f, w / f, h / f, t) for x, y, w, h, t in a], a.angle - angle, middle) for (_, f), a in got]
            return out
        found = readings(ready)

        def find_japanese(names):
            odd = [name for name in names if isinstance(found[name][0], list) and _maybe_japanese(found[name][0])]
            straight = {name: ready[name] for name in odd}
            for name, got in (readings(odd, 'ja') if odd else {}).items():
                page = ready[name][2]
                if isinstance(got[0], list) and _japanese(got[0], page, _scale(page, 1750)):
                    found[name] = got
                    japanese.add(name)
                else:
                    ready[name] = straight[name]
        if find_out:
            find_japanese(list(found))
        poor = {name: ready[name][2] for name, got in found.items() if name not in japanese and isinstance(got[0], list) and _sense(got[0]) < 40}
        turned = []
        for name, (better, angle) in (_upright(poor, folder, lang, check) if poor else {}).items():
            if better > 1.5 * _sense(found[name][0]) and better > 12:
                path, number, page = ready[name]
                ready[name] = path, number, page.rotate(angle, expand=True, fillcolor=255)
                turned.append(name)
        if turned:
            found.update(readings(turned))
            if find_out:
                find_japanese(turned)
        for name in japanese & set(found):
            check()
            page = ready[name][2]
            found[name][:2] = [r if isinstance(r, str) else kana.settle(r, page, _scale(page, 1750)) for r in found[name][:2]]
        fused = {name: fuse(got[0], *([] if isinstance(r, str) else r for r in got[1:])) for name, got in found.items() if isinstance(got[0], list)}
        missed = {}
        for name, words in fused.items():
            if _sense(found[name][0]) >= 12:
                page = ready[name][2]
                boxes = _missed(page, words, _scale(page, 1750), .45 if name in japanese else .25)
                if boxes:
                    missed[name] = boxes
        extra = _once_more(missed, ready, folder, {name: 'ja' if name in japanese else lang for name in missed}, check) if missed else {}
        for name, (path, number, _) in ready.items():
            first = found[name][0]
            if isinstance(first, str):
                out[path] = f'Windows cannot read this picture ({first})'[:160]
                continue
            new, unread = extra.get(name, ([], 0))
            words = [*fused[name], *((*w, bool(re.search(r'\d', w[4])), True) for w in new)]
            rows = layout(kana.runs(words) if name in japanese else words)
            own = (layers.get(path) or [])[number:number + 1]
            if own and own[0].strip():
                known = {digits(t) for t in re.findall(r'[\d,.]+', own[0])}
                for row in rows:
                    for cell in row:
                        cell.shaky = False
                        cell.unsure = any(digits(t) not in known for t in re.findall(r'\d[\d,.]*', cell.text))
            if isinstance(out.get(path), str):
                continue
            layer, scale = bool(own and own[0].strip()), _scale(ready[name][2], 1750)
            high = statistics.median([w[3] for w in first if len(w[4]) > 1] or [99]) / scale
            out.setdefault(path, []).append(Page(rows, layer, 0 if layer else unread, high < COARSE and not layer))
    return out


def text_of(pages):
    """What stands on the pages, row by row, cells divided by bars, unsure figures marked."""
    several = len(pages) > 1
    return '\n'.join((f'[第 {n} 页]\n' if several else '') + '\n'.join(page.lines())
                     + (f'\n[{page.unread} 处像文字的地方没有读出来]' if page.unread else '') for n, page in enumerate(pages, 1))


def grid(page):
    """The table on a page: [[text]], and {(row, column)} of the cells that are unsure."""
    rows = [r for r in page.rows if len(r) > 1]
    if len(rows) < 2:
        return [], set()
    wide = max(len(r) for r in rows)
    full = [r for r in rows if len(r) >= max(2, wide - 1)]
    spans = []  # columns: ranges that the cells of the fuller rows cover together
    for row in full:
        for cell in row:
            hit = [s for s in spans if min(s[1], cell.right) - max(s[0], cell.left) > 0]
            if hit:
                hit[0][0], hit[0][1] = min([cell.left, *(s[0] for s in hit)]), max([cell.right, *(s[1] for s in hit)])
                for s in hit[1:]:
                    spans.remove(s)
            else:
                spans.append([cell.left, cell.right])
    spans.sort()
    first, last = page.rows.index(rows[0]), page.rows.index(rows[-1])
    out, unsure = [], set()
    for row in page.rows[first:last + 1]:
        if len(row) == 1 and wide > 2 and not out:
            continue
        line = [''] * len(spans)
        for cell in row:
            at = max(range(len(spans)), key=lambda i: (min(spans[i][1], cell.right) - max(spans[i][0], cell.left), -abs(spans[i][0] - cell.left)))
            line[at] = f'{line[at]} {cell.text}'.strip()
            if cell.unsure:
                unsure.add((len(out), at))
        out.append(line)
    return out, unsure
