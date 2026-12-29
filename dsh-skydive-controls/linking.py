"""Keeps the figures of a text tied to the sheet they were read from.

A model often types a table that stands in the workbook, and sentences with its figures. A typed table that equals a sheet of
the workbook is linked to it, so `update` and flows renew it. When a flow runs with other data, a sentence gets the new figures if every
one of them is the figure of exactly one cell and nothing is judged; all other sentences are marked in the document itself, because
a report with last month's figures under this month's title must not look finished.
"""
import json
import re

import com
import tables

MARK = '【待更新】'
MOST_ROWS, MOST_SHEETS, MOST_COUNTED = 60, 12, 5000
_FIGURE = re.compile(r'(?<![\d.,A-Za-z])(?P<n>[-−]?\d[\d,]*(?:\.\d+)?)\s*(?P<u>[%％]|万|亿)?')
_COUNTED = re.compile(r'\s*(?:多)?(?:笔|条|行|张|单|件|份|人|名|户|个(?!月))')
_NO_FIGURE = re.compile(r'\{\{?.*?\}\}?|第\s*\d+')
_JUDGED = re.compile(r'最[高低多少大小好差佳强弱快慢]|第[一二三四五](?:名|位)|首位|居首|领先|落后|[高低多少大小优强弱]于|超过|超出|不足|超额|增长|下降|上升|减少|增加|下滑|回落|上涨|下跌|持平|相差|差距|差异|次之|其次|倒数|较[高低大小好差多少快慢]|更[高低大小好差多少]|'
                     r'偏[高低大小]|波动|平稳|集中|环比|同比|翻倍|达标|\b(?:highest|lowest|most|least|more|less|grew|rose|fell|increase|decrease|higher|lower|best|worst)\b', re.I)
_WEAK = re.compile(r'重点|关注|主要|突出|明显|贡献|拉动|拖累|稳定|良好|不错|加强|占|依赖|优势|改善|提升|亮点|短板|风险')
_HEAD = re.compile(r'(?:情况|分析|对比|比较|走势|趋势|变化|汇总|明细|概况|概览|一览|结构|占比|排名|分布|差异|建议)\s*[:：]?\s*$')
_LEAD = re.compile(r'\s*(?:(?:#{1,6}|[-*•·>]|\d{1,3}[.)、])\s+)?')
_SKIP = frozenset('op path file template book sheet kind style font color at size top number slide to width height under after chart picture image relation as on by where columns range align layout'.split())


# -- sheets --------------------------------------------------------------------------------------------------
def sheets_of(excel):
    """{name: {"names", "rows", "total"}} of the small sheets and {"count"} of the larger ones. Runs on the automation thread."""
    out = {}
    if not getattr(excel, 'book', None):
        return out
    before = excel.book, excel.source, list(excel.notes)
    try:
        book = excel.attach(None)
        for i in range(1, min(MOST_SHEETS * 2, int(book.Worksheets.Count)) + 1):
            com.check()
            sheet = book.Worksheets(i)
            name, high = str(sheet.Name), int(sheet.UsedRange.Rows.Count)
            if not 2 <= high <= MOST_COUNTED:
                continue
            _, table = excel.table({'sheet': name})
            one = {'count': len(table.rows)}
            if len(table.rows) <= MOST_ROWS and len(table.names) <= 20:
                one.update(names=list(map(str, table.names)), rows=[list(map(_plain, r)) for r in table.rows], total=list(map(_plain, table.below[-1][0])) if table.below else None)
            out[name] = one
    except com.Declined:
        raise
    except Exception:  # a sheet that cannot be read is only not linked
        pass
    finally:
        excel.app = None
        excel.book, excel.source, excel.notes = before
    return out


def _plain(value):
    return value if value is None or isinstance(value, (int, float, str)) else str(value)


def _same(typed, value):
    """Is this what a person would write for the value of the cell?"""
    if tables.blank(typed) or tables.blank(value):
        return tables.blank(typed) and tables.blank(value)
    if tables.is_number(value):
        if tables.is_number(typed):
            return abs(typed - value) <= max(.005, abs(value) * 1e-9)
        found = _FIGURE.fullmatch(str(typed).strip().lstrip('¥￥$').removesuffix('元').strip())
        return bool(found) and _matches(found, value)
    return tables.fold(str(typed)) == tables.fold(tables.show(value))


def _matches(found, value):
    number, unit = float(found['n'].replace(',', '').replace('−', '-')), {'%': .01, '％': .01, '万': 1e4, '亿': 1e8}.get(found['u'], 1)
    digits = len(found['n'].partition('.')[2])
    return abs(number - value / unit) <= .5 * 10 ** -digits + 1e-9 if digits or unit != 1 else abs(number - value) < .5 + 1e-9 and round(value) == number


def table_like(rows, sheets):
    """{"sheet": ...} for a typed table that is the list of a sheet, or None."""
    if not isinstance(rows, list) or len(rows) < 3 or not all(isinstance(r, (list, tuple)) and len(r) == len(rows[0]) for r in rows):
        return None
    head, body = [str(v or '') for v in rows[0]], rows[1:]
    total = body[-1] if tables.TOTAL.match(str(body[-1][0] or '')) else None
    body = body[:-1] if total else body
    for name, sheet in sheets.items():
        there = sheet.get('rows')
        if not there or len(body) < 2 or len(body) > len(there):
            continue
        columns = []
        for c in range(len(head)):
            fits = [k for k in range(len(sheet['names'])) if k not in columns and all(_same(r[c], there[i][k]) for i, r in enumerate(body))]
            fits.sort(key=lambda k: tables.fold(sheet['names'][k]) not in tables.fold(head[c]))
            if not fits:
                break
            columns.append(fits[0])
        if len(columns) < len(head) or not any(tables.is_number(there[0][k]) for k in columns):
            continue
        if total and (not sheet.get('total') or not all(_same(total[c], sheet['total'][k]) for c, k in enumerate(columns) if c)):
            continue
        out = {'sheet': name, 'columns': [sheet['names'][k] for k in columns], 'header': head}
        return out | ({'total': True} if total else {}) | ({'top': len(body)} if len(body) < len(there) or len(there) > 40 else {})
    return None


# -- when it is written ----------------------------------------------------------------------------------------
def link(verb, step, excel):
    """The step with its typed tables tied to their sheets, and the names of these sheets."""
    if verb not in ('word', 'slides') or str(step.get('op') or '').lower() not in ('new', 'create', 'add', 'append') or not _has_table(step) or not getattr(excel, 'book', None):
        return step, []
    sheets, found = sheets_of(excel), []
    if not any(s.get('rows') for s in sheets.values()):
        return step, []

    def tie(rows):
        got = table_like(rows, sheets)
        if got:
            found.append(got['sheet'])
        return got

    def walk(value):
        if isinstance(value, list):
            return [x for v in value for x in (_pieces(v, tie) if isinstance(v, str) else [walk(v)])]
        if isinstance(value, dict):
            return {k: (tie(v) or v) if k == 'table' and isinstance(v, list) else walk(v) if isinstance(v, (list, dict)) else v for k, v in value.items()}
        return value
    if verb == 'slides':
        slides = step.get('slides') or step.get('content')
        new = {**step, 'slides': walk(slides)} if isinstance(slides, (list, dict)) else step
        if new is not step:
            new.pop('content', None)
    else:
        import documents
        new = {k: v for k, v in step.items() if k not in ('text', 'content', 'blocks')}
        new['blocks'] = walk(documents.given_blocks(step))
    return (new, list(dict.fromkeys(found))) if found else (step, [])


def _has_table(step):
    return bool(re.search(r'"table": \[|\|\s*-{2,}|\|\s*:-|-:\s*\|', json.dumps(step, ensure_ascii=False, default=str)))


def _pieces(text, tie):
    """Markdown cut at its tables, as far as they can be tied to a sheet."""
    import documents
    out, lines, i, rest = [], text.replace('\r\n', '\n').split('\n'), 0, []
    while i < len(lines):
        if not (lines[i].strip().startswith('|') and lines[i].count('|') >= 2):
            rest.append(lines[i])
            i += 1
            continue
        end = i
        while end < len(lines) and lines[end].strip().startswith('|'):
            end += 1
        tied = tie(documents.blocks_of('\n'.join(lines[i:end]))[0][1]['table'])
        if tied:
            out += [r for r in ['\n'.join(rest)] if r.strip()] + [{'table': tied}]
            rest = []
        else:
            rest += lines[i:end]
        i = end
    return out + [r for r in ['\n'.join(rest)] if r.strip()] if out else [text]


# -- when a flow runs -------------------------------------------------------------------------------------------
class Fresh:
    """Puts the figures of `new` where those of `old` stood. `left` collects what has to be looked at."""

    def __init__(self, old, new, names, periods, same=False):
        self.old, self.new, self.names, self.periods, self.same = old, new, names, periods, same
        self.left, self.done = [], 0
        self.labels = {str(r[0]) for s in old.values() for r in s.get('rows') or () if isinstance(r[0], str) and len(r[0]) > 1}
        self.moved = {str(r[0]) for n, s in old.items() for r in s.get('rows') or () if isinstance(r[0], str)
                      and str(r[0]) not in {str(x[0]) for x in (new.get(names.get(n, n)) or {}).get('rows') or ()}}

    def step(self, args):
        kept = _SKIP | {'find', 'old', 'pairs'} if args.get('op') == 'replace' else _SKIP
        return {k: v if k in kept else self._value(v, k) for k, v in args.items()}

    def _value(self, value, key):
        if isinstance(value, str):
            return '\n'.join(self._line(line, key) for line in value.split('\n')) if '|' not in value else self._with_tables(value, key)
        if isinstance(value, list):
            return [self._value(v, key) for v in value]
        if isinstance(value, dict):
            out = {k: v if k in _SKIP or k == 'table' and isinstance(v, dict) else self._value(v, k) for k, v in value.items() if k != 'table' or not isinstance(v, list)}
            if isinstance(value.get('table'), list):
                out['table'] = value['table']
                self._typed_table(value['table'], out, 'title' if 'title' in value else 'caption')
            drawn = value.get('chart')
            if isinstance(drawn, dict) and not (drawn.get('sheet') or drawn.get('range') or drawn.get('file')) and (drawn.get('y') or drawn.get('series')):
                self._tell('手工写进去的图表数字', out, 'title' if 'title' in value else 'caption')
            return out
        return value

    def _tell(self, what, block, key):
        if self.same:
            return
        self.left.append(what)
        if not str(block.get(key) or '').startswith(MARK):
            block[key] = MARK + str(block.get(key) or '这里是上次手工写的数字')

    def _typed_table(self, rows, block, key):
        if any(re.search(r'\d', str(v)) for r in rows if isinstance(r, (list, tuple)) for v in r):
            self._tell('一张手工写进去的表：' + ' '.join(map(str, rows[0]))[:50], block, key)

    def _with_tables(self, text, key):
        out, inside = [], False
        for line in text.split('\n'):
            bar = line.strip().startswith('|') and line.count('|') >= 2
            if bar and not inside and not self.same:
                out.append(MARK + '下面这张表是上次手工写的，数字没有更新')
                self.left.append('一张手工写进去的表：' + line.strip(' |')[:50])
            out.append(line if bar else self._line(line, key))
            inside = bar
        return '\n'.join(out)

    def _line(self, line, key):
        lead = _LEAD.match(line)[0]
        parts = re.split(r'(?<=[。；;！!])', line[len(lead):])
        return lead + ''.join(self._sentence(p, '#' in lead or key in ('title', 'subtitle')) for p in parts)

    def _sentence(self, text, head=False):
        if not text.strip() or text.lstrip().startswith(MARK) or self.same:
            return text
        blind = [m.span() for m in self.periods.finditer(text)] + [m.span() for m in _NO_FIGURE.finditer(text)]
        figures = [m for m in _FIGURE.finditer(text) if not any(a <= m.start('n') < b for a, b in blind)]
        named = [n for n in self.labels if n in text]
        judged = _JUDGED.search(text) or named and _WEAK.search(text)
        if not figures and (not judged or head and not named and _HEAD.search(text)):
            return text if not (named and any(n in self.moved for n in named)) else self._mark(text)
        new = [] if judged or any(n in self.moved for n in named) else [self._figure(m, text, named) for m in figures]
        if not new or None in new:
            return self._mark(text)
        for found, now in reversed(list(zip(figures, new))):
            text = text[:found.start('n')] + now + text[found.end('n'):]
        self.done += len(new)
        return text

    def _mark(self, text):
        self.left.append(text.strip(' #*-|。；;')[:70])
        return MARK + text.lstrip()

    def _figure(self, found, text, named):
        """The new figure for one that stands in exactly one place, else None."""
        number = float(found['n'].replace(',', '').replace('−', '-'))
        before = [n for n in named if n in text[:found.start()]]
        owner = max(before, key=lambda n: text.rindex(n, 0, found.start()) + len(n), default=None)
        got = set()
        for name, sheet in self.old.items():
            now = self.new.get(self.names.get(name, name))
            if now is None:
                continue
            if not found['u'] and number == sheet['count'] and number >= 10 and _COUNTED.match(text, found.end()):
                got.add(float(now['count']))
            if not sheet.get('rows') or not now.get('rows') or abs(number) < 100 and '.' not in found['n']:
                continue
            for c, column in enumerate(sheet['names']):
                if column not in now['names']:
                    continue
                k = now['names'].index(column)
                if sheet.get('total') and tables.is_number(sheet['total'][c]) and _matches(found, sheet['total'][c]):
                    if owner and len(before) == 1 or not now.get('total') or not tables.is_number(now['total'][k]):
                        return None
                    got.add(now['total'][k])
                for row in sheet['rows']:
                    if tables.is_number(row[c]) and _matches(found, row[c]):
                        fits = [r for r in now['rows'] if r[0] == row[0]]
                        if str(row[0]) != owner or len(fits) != 1 or not tables.is_number(fits[0][k]):
                            return None
                        got.add(fits[0][k])
        if len(got) != 1:
            return None
        value = got.pop() / {'%': .01, '％': .01, '万': 1e4, '亿': 1e8}.get(found['u'], 1)
        digits = len(found['n'].partition('.')[2])
        if not digits and not found['u'] and abs(value - round(value)) > 1e-9:
            digits = 2
        return f'{value:,.{digits}f}' if ',' in found['n'] or abs(number) < 1000 else f'{value:.{digits}f}'
