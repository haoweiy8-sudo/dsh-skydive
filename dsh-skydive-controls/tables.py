"""What a table contains and what follows from it: kinds of columns, conditions, groups, statistics, cleaning, joins.

Plain Python on plain values, on this PC. No Excel, no model and no network, so every number here can be tested.
Dates are Excel serial numbers (days since 1899-12-30) all the way through, as Excel itself hands them over.
"""
from collections import Counter, OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from functools import lru_cache
import math
import re
import statistics

EPOCH = datetime(1899, 12, 30)
TOTAL = re.compile(r'^\s*(?:合\s*计|总\s*计|小\s*计|共\s*计|累\s*计|汇\s*总|合計|総計|小計|(?:grand |sub)?totals?)\s*[:：]?\s*$', re.I)
_MONEY = re.compile(r'[￥¥$€£元円]|rmb|cny|usd|jpy|人民币', re.I)
_NUMBER = re.compile(r'[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:e[+-]?\d+)?|[+-]?\.\d+', re.I)
_IDS = re.compile(r'编号|序号|单号|工号|学号|卡号|账号|帐号|证件|身份证|电话|手机|邮编|条码|代码|编码|番号|\b(?:id|no|code|phone|tel|zip|sku|key)\b|(?:id|no|code)$', re.I)
_RATE = re.compile(r'率|占比|比例|百分比|单价|均价|价格|评分|得分|年龄|温度|折扣|指数|rate|ratio|percent|price|score|age\b|average|avg', re.I)
_AMOUNT = re.compile(r'销售额|金额|收入|营收|营业额|成交额|利润|毛利|费用|支出|成本|总价|总额|薪|工资|销量|数量|件数|人数|amount|revenue|sales|profit|cost|total|qty|quantity|volume|売上|金額|数量', re.I)
_DATE_TEXT = (
    re.compile(r'(?P<y>\d{4})\s*[-/.年]\s*(?P<m>\d{1,2})\s*[-/.月]\s*(?P<d>\d{1,2})\s*日?(?:[T\s]+(?P<H>\d{1,2}):(?P<M>\d{2})(?::(?P<S>\d{2}))?(?:\.\d+)?)?'),
    re.compile(r'(?P<y>\d{4})\s*[-/年]\s*(?P<m>\d{1,2})\s*月?'),
    re.compile(r'(?P<y>(?:19|20)\d{2})(?P<m>0[1-9]|1[0-2])(?P<d>0[1-9]|[12]\d|3[01])'),
)


def truthy(value):
    """What a model writes for "yes": true, 1, "yes", "是", "on"."""
    if isinstance(value, str):
        return value.strip().lower() in ('true', 'yes', '1', '是', 'on')
    return isinstance(value, (int, float)) and value != 0


class DataError(ValueError):
    """Something about the request or the data; the text goes to the model."""


# -- single values --------------------------------------------------------------------------------------
def blank(value):
    return value is None or isinstance(value, str) and not value.strip()


def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


_WIDE = {**{code: code - 0xFEE0 for code in range(ord('！'), ord('～') + 1)}, 0x3000: ' '}


def half(text):
    """Full-width digits, letters and signs as ordinary ones."""
    text = str(text)
    return text if text.isascii() else text.translate(_WIDE)


def to_number(value):
    """1,234.5 / ￥1,200 / 12% / (300) / 1.2万 -> the number, else None."""
    if is_number(value):
        return value
    return _number_in(value) if isinstance(value, str) else None


@lru_cache(maxsize=1 << 17)  # the same texts come again in thousands of rows
def _number_in(value):
    text = _MONEY.sub('', half(value)).replace('，', ',').replace('−', '-').strip()
    sign, scale = 1, 1
    if text.startswith('(') and text.endswith(')'):
        sign, text = -1, text[1:-1].strip()
    if text.endswith('%'):
        scale, text = 0.01, text[:-1].strip()
    elif text[-1:] in ('万', '萬', '亿', '億'):
        scale, text = (1e4 if text[-1] in '万萬' else 1e8), text[:-1].strip()
    if not _NUMBER.fullmatch(text):
        return None
    number = float(text.replace(',', '')) * scale * sign
    number = round(number, 10)
    return int(number) if number.is_integer() and abs(number) < 1e15 and '.' not in text else number


def to_date(value):
    """The serial number of a date written as text, else None."""
    return _date_in(value) if isinstance(value, str) else None


@lru_cache(maxsize=1 << 17)
def _date_in(value):
    text = half(value).strip()
    if not text[:4].isdigit():
        return None
    for pattern in _DATE_TEXT:
        found = pattern.fullmatch(text)
        if found:
            part = {k: int(v) for k, v in found.groupdict().items() if v}
            try:
                moment = datetime(part['y'], part['m'], part.get('d', 1), part.get('H', 0), part.get('M', 0),
                                  part.get('S', 0))
            except ValueError:
                return None
            return serial(moment)
    return None


def serial(moment):
    gap = moment - EPOCH
    days = gap.days + gap.seconds / 86400
    return int(days) if float(days).is_integer() else days


def moment(number):
    return EPOCH + timedelta(days=float(number))


def show(value, kind='text', digits=None):
    """A value the way a person writes it."""
    if blank(value):
        return ''
    if kind == 'date' and is_number(value) and 0 < value < 2958466:
        when = moment(value)
        return when.strftime('%Y-%m-%d') + (when.strftime(' %H:%M') if when.hour or when.minute else '')
    if isinstance(value, bool):
        return 'TRUE' if value else 'FALSE'
    if is_number(value):
        if digits is None:
            digits = 0 if float(value).is_integer() else 2 if abs(value) >= 1 else 4
        return f'{value:,.{digits}f}'
    return str(value).strip()


def fold(value):
    """For comparing texts: spaces, case and character width do not matter."""
    return _folded(value) if isinstance(value, str) else value


@lru_cache(maxsize=1 << 17)
def _folded(value):
    return ''.join(half(value).split()).casefold()


# -- tables ---------------------------------------------------------------------------------------------
@dataclass
class Column:
    name: str
    kind: str = 'text'  # number, date, text, bool, mixed, empty
    role: str = 'text'  # measure, rate, time, group, id, text
    filled: int = 0
    distinct: int = 0
    odd: int = 0  # numbers and dates that are stored as text


@dataclass
class Table:
    """`top` and `left` are the zero-based position of the first data row and column on the sheet."""
    names: list
    rows: list
    top: int = 1
    left: int = 0
    head: int = 1  # rows of the header
    totals: int = 0  # rows with totals that were left out below
    columns: list = field(default_factory=list)
    where: str = ''
    unit: str = ''  # 万元, when a line above the table says so
    layered: bool = False  # a title or several header rows: a report made for people
    merged: dict = field(default_factory=dict)  # cell of `rows` -> its merged area, all counted from `rows`
    below: list = field(default_factory=list)  # [(row, its number on the sheet)] of the totals that were left out
    places: list = field(default_factory=list)  # rows of the sheet that `rows` came from, when they do not simply follow each other

    @property
    def figures(self):
        return {i for i, c in enumerate(self.columns) if c.kind == 'number' and c.role in ('measure', 'rate')}

    def index(self, name):
        letter = str(name or '').strip()
        if re.fullmatch(r'[A-Z]{1,2}', letter) and fold(letter) not in [fold(str(n)) for n in self.names]:
            place = 0
            for sign in letter:
                place = place * 26 + ord(sign) - 64
            if 0 <= place - 1 - self.left < len(self.names):
                return place - 1 - self.left
        return find_column(self.names, name)

    def values(self, name):
        i = self.index(name)
        return [row[i] for row in self.rows]

    def column(self, name):
        return self.columns[self.index(name)]


def find_column(names, wanted):
    """By exact name, then by the only name that contains it. An Excel letter works too when nothing is called like it."""
    key = fold(str(wanted if wanted is not None else '').strip().strip('[]"\''))
    folded = [fold(str(name)) for name in names]
    if key in folded:
        return folded.index(key)
    bare = [re.sub(r'[-_·/|\s]', '', name) for name in (key, *folded)]  # "1月实际" for "1月-实际"
    if bare[0] and bare[1:].count(bare[0]) == 1:
        return bare.index(bare[0], 1) - 1
    near = [i for i, name in enumerate(folded) if key and (key in name or name and name in key and len(name) > 1)]
    if len(near) == 1:
        return near[0]
    raise DataError(f'There is {"no column" if not near else "more than one column like"} "{wanted}". The columns are: '
                    + ', '.join(map(str, names))[:600])


_ADDS_UP = re.compile(r'=(?:SUM|AVERAGE|COUNT|MAX|MIN)\(\$?([A-Z]{1,3})\$?(\d+):\$?([A-Z]{1,3})\$?(\d+)\)', re.I)


def short_sums(formulas, values, row, col):
    """Totals below a column that leave out a number between their range and themselves. (row, col): the first cell, counted from 1."""
    out = []
    for r, line in enumerate(formulas):
        for c, text in enumerate(line):
            found = (_ADDS_UP.fullmatch(text.replace(' ', '')) if isinstance(text, str) and text.startswith('=')
                     else None)
            if not found or found[1].upper() != found[3].upper():
                continue
            letter, place = found[1].upper(), 0
            for sign in letter:
                place = place * 26 + ord(sign) - 64
            last = int(found[4]) - row
            if place != col + c or not 0 <= last < r:
                continue
            left = [i for i in range(last + 1, r)
                    if is_number(values[i][c]) and not str(formulas[i][c]).startswith('=')]
            if left:
                out.append(f'{letter}{row + r} covers {letter}{found[2]}:{letter}{found[4]} but leaves out '
                           + ', '.join(f'{letter}{row + i} ({show(values[i][c])})' for i in left[:4]))
    return out


_AMOUNT = re.compile(r'价|金额|数量|费用|\b(?:price|amount|qty|cost)\b', re.I)
_ADDRESS = re.compile(r'链接|网址|\b(?:url|link)s?\b', re.I)


def misnamed(table):
    """Columns whose name cannot fit what they hold: prices that are web addresses, links that are numbers."""
    out = []
    for i, name in enumerate(table.names):
        values = [row[i] for row in table.rows if not blank(row[i])]
        if _ADDRESS.search(str(name)):
            wrong = [v for v in values if is_number(v)]
        elif _AMOUNT.search(str(name)):
            wrong = [v for v in values if isinstance(v, str) and re.match(r'https?://', v)]
        else:
            continue
        if len(wrong) * 2 > len(values):
            out.append((str(name), show(wrong[0])[:60]))
    return out


class Title(str):
    """A day that heads a column: 2026-01-01 above the figures of January."""


def day_titles(block):
    """The block with days written as text marked as names, where the first row below them holds other things than days."""
    for r, row in enumerate(block[:10]):
        days = [c for c, v in enumerate(row) if isinstance(v, str) and to_number(v) is None and to_date(v) is not None]
        below = next((line for line in block[r + 1:] if any(not blank(v) for v in line)), None)
        if (len(days) > 1 and below and any(is_number(to_number(below[c])) for c in days)
                and all(blank(below[c]) or to_number(below[c]) is not None for c in days)):
            block[r] = [Title(v.strip()) if c in days else v for c, v in enumerate(row)]
    return block


def title(value):
    """The name that a header cell gives its column: 2024 is a year here, not 2,024."""
    return str(int(value)) if is_number(value) and 1900 <= value <= 2100 and float(value).is_integer() else show(value)


def _headerish(row):
    cells = [v for v in row if not blank(v)]
    return bool(cells) and all(isinstance(v, Title) or isinstance(v, str) and to_number(v) is None and to_date(v) is None or
                               is_number(v) and 1900 <= v <= 2100 and len(cells) > 1
                               and any(isinstance(c, str) for c in cells) for v in cells)


def regions(grid):
    """[(top, bottom, left, right)] of the blocks on a sheet that are separated by empty rows and columns; bounds exclusive."""
    height, width = len(grid), max(map(len, grid), default=0)
    used = [[c for c, v in enumerate(row) if v is not None and (type(v) is not str or v.strip())] for row in grid]
    out, start = [], None
    for r in range(height + 1):
        if r < height and used[r]:
            start = r if start is None else start
            continue
        if start is None:
            continue
        columns, first = set().union(*used[start:r]), None
        if len(columns) == max(columns) - min(columns) + 1:  # one block without a gap
            out.append((start, r, min(columns), max(columns) + 1))
            start = None
            continue
        for c in range(width + 1):
            if c in columns:
                first = c if first is None else first
            elif first is not None:
                rows = [i for i in range(start, r) if any(first <= x < c for x in used[i])]
                if rows:
                    out.append((rows[0], rows[-1] + 1, first, c))
                first = None
        start = None
    # An empty row in the middle of a list does not end it: join when what follows continues the same columns without a
    # header.
    joined = []
    for block in sorted(out, key=lambda b: (b[2], b[0])):
        last = joined[-1] if joined else None
        if last and last[2] <= block[2] and block[3] <= last[3] and block[0] - last[1] <= 2 and last[1] - last[0] >= 3 \
                and not _headerish(grid[block[0]][block[2]:block[3]]) and block[3] - block[2] >= 2:
            joined[-1] = (last[0], block[1], last[2], last[3])
        else:
            joined.append(block)
    return sorted(joined, key=lambda b: -(b[1] - b[0]) * (b[3] - b[2]))


def read_table(grid, *, region=None, offset=(0, 0), dates=(), merged=()):
    """Find the header, the data and the totals in a block of cells. `dates` are columns that Excel shows as dates,
    `merged` the areas of merged cells as (top, left, bottom, right), the ends included."""
    from reports import heading, is_foot, unit_in  # reports.py builds on this module
    if region is None:
        found = regions(grid)
        if not found:
            raise DataError('This sheet is empty')
        region = found[0]
    top, bottom, left, right = region
    block = [list(row[left:right]) + [None] * max(0, right - max(left, len(row))) for row in grid[top:bottom]]
    block = day_titles(block)
    joined = {(r - top, c - left): (a - top, b - left, d - top, e - left) for a, b, d, e in merged
              if top <= a and d < bottom and left <= b and e < right for r in range(a, d + 1) for c in range(b, e + 1)}
    report = heading(block, joined)
    wide = max(sum(not blank(v) for v in row) for row in block[:40])
    head = report.first if report else next((i for i, row in enumerate(block[:15])
                 if sum(not blank(v) for v in row) >= max(1, math.ceil(.6 * wide)) and _headerish(row)), None)
    rows_of_head = 1
    if report:
        names, rows_of_head = report.names, report.rows
    elif head is None:
        head, rows_of_head = 0, 0
        names = [f'列{i + 1}' for i in range(right - left)]
    else:
        names = [title(v) for v in block[head]]
        above = block[head - 1] if head else None
        # merged group headings above the names
        if above and 2 <= sum(not blank(v) for v in above) and any(blank(v) for v in above):
            group = ''
            for i, value in enumerate(above):
                group = show(value) or group
                names[i] = f'{group}-{names[i]}' if group and names[i] and group != names[i] else names[i] or group
        elif (any(not n for n in names) and head + 1 < len(block) and _headerish(block[head + 1])
              and len(block) > head + 2
                and not _headerish(block[head + 2])):
            group = ''
            for i, value in enumerate(block[head + 1]):
                group, below = names[i] or group, title(value)
                names[i] = f'{group}-{below}' if below and group else below or group
            rows_of_head = 2
    seen = Counter()
    for i, name in enumerate(names):
        name = re.sub(r'\s+', ' ', name).strip() or f'列{i + 1}'
        seen[name] += 1
        names[i] = name if seen[name] == 1 else f'{name}_{seen[name]}'
    first = head + rows_of_head
    rows, below, start, notes = block[first:], [], top + first + offset[0], []
    while rows and (all(blank(v) for v in rows[-1]) or is_foot(rows[-1])
                    or any(isinstance(v, str) and TOTAL.match(v) for v in rows[-1][:3])):
        row = rows.pop()
        if is_foot(row):
            notes += [v for v in row if not blank(v)]
        elif any(not blank(v) for v in row):
            below.insert(0, (row, start + len(rows) + 1))
    table = Table(names, rows, start, left + offset[1], rows_of_head, len(below), below=below,
                  unit=unit_in([*(report.words if report else ()), *notes]), layered=bool(report))
    table.merged = {(r - first, c): (a - first, b, d - first, e) for (r, c), (a, b, d, e) in joined.items()
                    if first <= r < first + len(rows)}
    return describe(table, {c - left for c in dates})


def describe(table, dates=()):
    table.columns = [_column(name, [row[i] for row in table.rows], i in dates) for i, name in enumerate(table.names)]
    return table


def _column(name, values, dated=False):
    there = [v for v in values if v is not None and (type(v) is not str or v.strip())]
    pure = set(map(type, there)) <= {int, float} and all(map(math.isfinite, there))  # nothing but numbers, as in most columns
    column = Column(name, filled=len(there), distinct=len(set(there) if pure else {fold(v) for v in set(there)}))
    if not there:
        column.kind = column.role = 'empty'
        return column
    numbers = len(there) if pure else sum(is_number(v) for v in there)
    texts = [] if pure else [v for v in there if isinstance(v, str)]
    as_number, as_date = sum(to_number(v) is not None for v in texts), sum(to_date(v) is not None for v in texts)
    codes = sum(bool(re.fullmatch(r'0\d+|\d{11,}', v.strip())) for v in texts)
    total = len(there)
    # days that nobody has formatted as such: 45,931 is 2025-10-01
    if not dated and re.search(r'日期|(?<![生])日$|时间|date|日付', name, re.I):
        dated = numbers >= .5 * total and all(20_000 <= v <= 80_000 for v in there if is_number(v))
    if not pure and sum(isinstance(v, bool) for v in there) / total > .9:
        column.kind = 'bool'
    elif dated and numbers + as_date >= .8 * total:
        column.kind, column.odd = 'date', as_date
    elif as_date and as_date + (numbers if dated else 0) >= .8 * total and as_date > as_number * .5 and not numbers:
        column.kind, column.odd = 'date', as_date
    elif numbers + as_number >= .8 * total and codes < .5 * total and not (_IDS.search(name) and texts):
        column.kind, column.odd = 'number', as_number
    elif numbers and texts and min(numbers, len(texts)) > .1 * total:
        column.kind = 'mixed'
    if column.kind == 'date':
        column.role = 'time'
    elif column.kind == 'number':
        clean = there if pure else [to_number(v) for v in there]
        whole = all(v is not None and float(v).is_integer() for v in clean)
        if (_IDS.search(name) and not _AMOUNT.search(name)
                or whole and column.distinct == total > 20 and clean == sorted(clean, key=lambda v: (v is None, v))
                and clean[-1] - clean[0] == total - 1):
            column.role = 'id'
        elif (whole and all(1900 <= v <= 2100 for v in clean) and re.search(r'年|year', name, re.I)
              or re.fullmatch(r'\s*(?:月份?|月|季度|周|month|quarter|week)\s*', name, re.I)):
            column.role = 'group'
        else:
            column.role = 'rate' if _RATE.search(name) and not re.search(r'总|合计|total', name, re.I) else 'measure'
    elif column.kind in ('text', 'bool', 'mixed'):
        if _IDS.search(name) and column.distinct > .5 * total or column.distinct == total > 30:
            column.role = 'id'
        else:
            column.role = 'group' if column.distinct <= max(12, min(200, .5 * total)) and total else 'text'
            if column.role == 'group' and statistics.fmean(len(str(v)) for v in there) > 40:
                column.role = 'text'
    return column


def by_role(table, *roles):
    return [c for c in table.columns if c.role in roles]


def measures(table):
    """Numeric columns, the most telling first: named like an amount, then sums before rates."""
    found = by_role(table, 'measure', 'rate')

    def weight(column):
        named = _AMOUNT.search(column.name)
        first = re.search(r'销售额|金额|收入|营收|成交额|营业额|revenue|sales|amount|売上', column.name, re.I)
        return (not first, column.role == 'rate', not named, table.names.index(column.name))
    return sorted(found, key=weight)


def groups(table, most=40):
    """Columns to group by, the handiest first: between 2 and about a dozen different values."""
    return sorted((c for c in by_role(table, 'group') if 2 <= c.distinct <= most),
                  key=lambda c: (c.distinct > 12, abs(c.distinct - 5), table.names.index(c.name)))


# -- conditions -----------------------------------------------------------------------------------------
_OPS = {'=': '=', '==': '=', '等于': '=', '是': '=', '为': '=', 'eq': '=', 'is': '=', 'equals': '=', 'in': '=', '属于': '=',
        '!=': '<>', '<>': '<>', '≠': '<>', '不等于': '<>', '不是': '<>', 'ne': '<>', 'not in': '<>',
        '>': '>', '大于': '>', '高于': '>', '超过': '>', '晚于': '>', 'gt': '>', '<': '<', '小于': '<', '低于': '<', '早于': '<',
        'lt': '<',
        '>=': '>=', '≥': '>=', '不小于': '>=', '不低于': '>=', '至少': '>=', '大于等于': '>=', 'gte': '>=', 'ge': '>=',
        '<=': '<=', '≤': '<=', '不大于': '<=', '不超过': '<=', '至多': '<=', '小于等于': '<=', 'lte': '<=', 'le': '<=',
        '包含': 'has', '含': 'has', 'contains': 'has', 'has': 'has', 'like': 'has', '不包含': 'lacks', '不含': 'lacks',
        'not contains': 'lacks', 'lacks': 'lacks',
        '开头是': 'starts', '开头': 'starts', '以…开头': 'starts', 'startswith': 'starts', 'starts': 'starts',
        'starts with': 'starts',
        '结尾是': 'ends', '结尾': 'ends', 'endswith': 'ends', 'ends': 'ends', 'ends with': 'ends',
        '介于': 'between', 'between': 'between', '在…之间': 'between', '为空': 'empty', '是空': 'empty', 'empty': 'empty',
        'is empty': 'empty', 'blank': 'empty',
        '不为空': 'filled', '非空': 'filled', 'not empty': 'filled', 'filled': 'filled', 'not blank': 'filled',
        '前': 'top', 'top': 'top', '最大': 'top', '后': 'bottom', 'bottom': 'bottom', '最小': 'bottom', '重复': 'twice',
        'duplicate': 'twice', 'duplicates': 'twice',
        '唯一': 'once', 'unique': 'once', '高于平均': 'above', '高于平均值': 'above', 'above average': 'above', '低于平均': 'below',
        '低于平均值': 'below', 'below average': 'below'}
_ALONE = ('empty', 'filled', 'twice', 'once', 'above', 'below')
_WRITTEN = re.compile(r'\s*(?P<op>' + '|'.join(re.escape(op)
                                               for op in sorted((o for o in _OPS
        if not re.fullmatch(r'eq|is|ne|gt|lt|ge|le|gte|lte|has|in|top|ends|starts|为|是|前|后|含|empty|blank|filled|lacks|unique', o)), key=len, reverse=True))
                      + r'|(?:前|后|top|bottom)(?=\s*\d)|(?:是|为)(?=.)|\b(?:not )?in\b)\s*(?P<value>.*)', re.I | re.S)


@dataclass
class Condition:
    column: str
    op: str
    value: object = None

    def __str__(self):
        words = {'has': '包含', 'lacks': '不包含', 'starts': '开头是', 'ends': '结尾是', 'between': '介于', 'empty': '为空',
                 'filled': '不为空',
                 'top': '最大的前', 'bottom': '最小的前', 'twice': '有重复', 'once': '不重复', 'above': '高于平均', 'below': '低于平均'}
        value = ('' if self.op in _ALONE else ('~' if self.op == 'between' else '|').join(map(str, self.value))
                 if isinstance(self.value, (list, tuple)) else str(self.value))
        return f'{self.column}{words.get(self.op, self.op)}{value}'


def condition(raw, names):
    """From {"col","op","value"} or from words such as `销售额>=1000`, `地区=华东|华北`, `日期 介于 2026-01-01~2026-03-31`."""
    if isinstance(raw, dict):
        name = next((raw[k] for k in ('col', 'column', 'field', 'name', '列') if k in raw), None)
        op = str(raw.get('op') or raw.get('operator') or '=').strip().lower()
        value = next((raw[k] for k in ('value', 'values', 'val', 'v') if k in raw), None)
        if name is None and len(raw) == 1:
            (name, value), = raw.items()
        if op not in _OPS:
            raise DataError(f'Unknown condition "{op}". Use = <> > >= < <= has lacks starts ends between empty filled top bottom duplicate')
        if op in ('in', 'not in', '属于') and isinstance(value, str):
            value = [part.strip() for part in re.split(r'[|｜、,，]', value) if part.strip()]
        op = _OPS[op]
    elif isinstance(raw, (list, tuple)) and len(raw) == 3:
        return condition(dict(col=raw[0], op=raw[1], value=raw[2]), names)
    else:
        text = str(raw).strip()
        found = None
        for name in sorted(names, key=len, reverse=True):  # the longest name that the text begins with
            begun = re.match(r'\[?\s*' + r'\s*'.join(map(re.escape, half(name).split())) + r'\s*\]?', half(text), re.I)
            if begun and (found := _WRITTEN.fullmatch(half(text)[begun.end():])):
                break
        if not found:
            split = re.fullmatch(r'\s*(?P<name>[^<>=!≥≤≠]+?)\s*(?P<op><>|!=|>=|<=|==|[<>=≥≤≠])\s*(?P<value>.*)',
                                 half(text), re.S)
            if not split:
                raise DataError(f'Condition not understood: "{text[:80]}". Write it like "销售额>=1000" or {{"col":"地区","op":"=","value":["华东","华北"]}}')
            name, found = split['name'], split
        op, value = _OPS[found['op'].lower()], found['value'].strip()
        if op in _ALONE:
            value = None
        elif op == 'between':
            value = [part for part in re.split(r'\s*(?:~|～|到|至|and|,|，)\s*', value.replace('之间', '')) if part]
        elif (found['op'].lower() in ('in', 'not in', '属于')
              or op in ('=', '<>') and re.fullmatch(r'[\[(].*[,，].*[\])]', value)):
            value = [part.strip(' "\'“”') for part in re.split(r'[|｜、,，]', value.strip('[]()（）')) if part.strip()]
        elif op in ('=', '<>', 'has', 'lacks') and re.search(r'[|｜、]', value):
            value = [part.strip() for part in re.split(r'[|｜、]', value) if part.strip()]
        if isinstance(value, str):
            value = value.strip('"\'“”')
    name = names[find_column(names, name)]
    if op == 'between' and (not isinstance(value, (list, tuple)) or len(value) != 2):
        raise DataError(f'"between" for {name} needs two values')
    if op in ('top', 'bottom'):
        value = to_number(re.sub(r'[名个条项位行]', '', str(value)))
        if not value or value < 1:
            raise DataError(f'"{op}" for {name} needs a number, like "{name} 前10"')
    elif op not in _ALONE and value is None:
        raise DataError(f'The condition for {name} has no value')
    return Condition(name, op, value)


def comparable(value, kind):
    """The value in the terms of its column, so that '2026-01-05' meets a date and '1,200' a number."""
    if kind == 'date':
        return value if is_number(value) else to_date(value)
    if kind == 'number':
        return to_number(value)
    number = to_number(value) if not isinstance(value, str) else None
    return number if number is not None else fold(show(value))


def select(table, conditions, any_of=False):
    """The row numbers that meet the conditions."""
    conditions = [c if isinstance(c, Condition) else condition(c, table.names) for c in _as_list(conditions)]
    if not conditions:
        return [i for i, row in enumerate(table.rows) if not all(map(blank, row))]
    keeps = [_meets(table, c) for c in conditions]
    return [i for i in range(len(table.rows)) if (any if any_of else all)(keep[i] for keep in keeps)]


def _as_list(value):
    return ([] if value is None or value == '' else list(value)
            if isinstance(value, (list, tuple))
            and not (len(value) == 3 and isinstance(value[1], str) and value[1] in _OPS) else [value])


def _meets(table, c):
    i, column = table.index(c.column), table.column(c.column)
    raw, kind = [row[i] for row in table.rows], column.kind
    values = [None if blank(v) else comparable(v, kind) for v in raw]
    if c.op == 'empty':
        return [blank(v) for v in raw]
    if c.op == 'filled':
        return [not blank(v) for v in raw]
    if c.op in ('twice', 'once'):
        count = Counter(v for v in values if v is not None)
        return [v is not None and (count[v] > 1) == (c.op == 'twice') for v in values]
    if c.op in ('above', 'below'):
        numbers = [v for v in values if is_number(v)]
        mean = statistics.fmean(numbers) if numbers else 0
        return [is_number(v) and (v > mean if c.op == 'above' else v < mean) for v in values]
    if c.op in ('top', 'bottom'):
        ranked = sorted((n for n, v in enumerate(values) if is_number(v)), key=lambda n: values[n],
                        reverse=c.op == 'top')
        keep = set(ranked[:int(c.value)])
        return [n in keep for n in range(len(values))]
    wanted = list(c.value) if isinstance(c.value, (list, tuple)) else [c.value]
    if c.op in ('has', 'lacks', 'starts', 'ends'):
        texts, needles = [fold(show(v, kind)) for v in raw], [fold(str(w)) for w in wanted]
        test = {'has': lambda t: any(n in t for n in needles), 'lacks': lambda t: not any(n in t for n in needles),
                'starts': lambda t: any(t.startswith(n) for n in needles),
                'ends': lambda t: any(t.endswith(n) for n in needles)}[c.op]
        return [test(t) for t in texts]
    limits = []
    for word in wanted:
        limit = comparable(word, kind)
        if limit is None:
            raise DataError(f'"{word}" is not a {"date" if kind == "date" else "number"}, but the column {c.column} holds {kind}s')
        limits.append(limit)
    # a month means the whole month
    if kind == 'date' and all(isinstance(w, str) and re.fullmatch(r'\d{4}[-/年]\d{1,2}月?', half(w).strip())
                              for w in wanted):
        ends = [_add_months(v, 1) for v in limits]
    elif kind == 'date':
        ends = [math.floor(v) + 1 if float(v).is_integer() else v for v in limits]  # a day means until midnight
    else:
        ends = limits
    if c.op == 'between':
        low, high = min(limits), max(ends) if kind == 'date' else max(limits)
        return [v is not None and low <= v and (v < high if kind == 'date' and high != max(limits) else v <= high)
                for v in values]
    dated = kind == 'date'

    def one(v):
        if v is None:
            return c.op == '<>'
        if c.op in ('=', '<>'):
            same = any(low <= v < high if dated and high != low else v == low for low, high in zip(limits, ends))
            return same == (c.op == '=')
        if type(v) is not type(limits[0]) and not (is_number(v) and is_number(limits[0])):
            return False
        return {'>': v >= ends[0] if dated and ends[0] != limits[0] else v > limits[0], '>=': v >= limits[0],
                '<': v < limits[0],
                '<=': v < ends[0] if dated and ends[0] != limits[0] else v <= limits[0]}[c.op]
    return [one(v) for v in values]


def _add_months(number, months):
    when = moment(number)
    month = when.year * 12 + when.month - 1 + months
    return serial(datetime(month // 12, month % 12 + 1, 1))


# -- groups ---------------------------------------------------------------------------------------------
HOW = {'sum': 'sum', '求和': 'sum', '合计': 'sum', '总和': 'sum', '总计': 'sum', 'total': 'sum', 'avg': 'avg', 'average': 'avg',
       'mean': 'avg', '平均': 'avg', '平均值': 'avg', '均值': 'avg',
       'count': 'count', '计数': 'count', '数量': 'count', '次数': 'count', '个数': 'count', 'distinct': 'distinct',
       'unique': 'distinct', '去重': 'distinct', '去重计数': 'distinct', 'nunique': 'distinct',
       'max': 'max', '最大': 'max', '最大值': 'max', 'min': 'min', '最小': 'min', '最小值': 'min', 'median': 'median',
       '中位数': 'median', 'std': 'std', 'stdev': 'std', '标准差': 'std'}
HOW_NAME = {'sum': '合计', 'avg': '平均', 'count': '计数', 'distinct': '去重计数', 'max': '最大', 'min': '最小', 'median': '中位数',
            'std': '标准差'}
UNITS = {'day': 'day', '日': 'day', '天': 'day', '按日': 'day', 'week': 'week', '周': 'week', '按周': 'week', 'month': 'month',
         '月': 'month', '月份': 'month', '按月': 'month',
         'quarter': 'quarter', '季': 'quarter', '季度': 'quarter', '按季度': 'quarter', 'year': 'year', '年': 'year',
         '年度': 'year', '按年': 'year', 'weekday': 'weekday', '星期': 'weekday'}


@dataclass
class Key:
    """How rows are put into groups by one column: by its values, by a span of time or by steps of a number."""
    column: str
    unit: str = ''  # one of UNITS
    step: float = 0

    @property
    def title(self):
        return f'{self.column}（{ {"day": "日", "week": "周", "month": "月", "quarter": "季度", "year": "年", "weekday": "星期"}[self.unit]}）' if self.unit else self.column


@dataclass
class Measure:
    column: str
    how: str = 'sum'

    @property
    def title(self):
        return '行数' if self.column == '*' else f'{self.column}{HOW_NAME[self.how]}'


def key_of(raw, table):
    if isinstance(raw, dict):
        name, unit = (next((raw[k] for k in ('col', 'column', 'field', 'name') if k in raw), None),
                      str(raw.get('by') or raw.get('unit') or raw.get('step') or ''))
    else:
        name, unit = str(raw), ''
        if fold(name) not in map(fold, table.names):
            name, _, unit = re.sub(r'[（(]\s*([^（()）]+)\s*[)）]\s*$', r':\1', name).replace('：', ':').rpartition(':')
            if not name:
                name, unit = unit, ''
    name = table.names[table.index(name)]
    kind, unit = table.column(name).kind, unit.strip().lower()
    if kind == 'date':
        if unit and unit not in UNITS:
            raise DataError(f'"{unit}" is no span of time. Use day, week, month, quarter, year or weekday')
        if not unit:
            days = [v for v in (comparable(v, 'date') for v in table.values(name)) if v is not None]
            span = max(days) - min(days) if days else 0
            firsts = len(set(days)) > 1 and all(moment(d).day == 1 for d in set(days))  # months, written as 2026年1月
            unit = 'day' if span <= 45 and not firsts else 'month' if span <= 1100 else 'year'
        return Key(name, UNITS[unit])
    if unit:
        step = to_number(unit)
        if kind != 'number' or not step or step <= 0:
            raise DataError(f'{name} holds {kind}s, so it cannot be grouped by "{unit}"')
        return Key(name, step=step)
    return Key(name)


def measure_of(raw, table):
    if isinstance(raw, dict):
        name, how = (next((raw[k] for k in ('col', 'column', 'field', 'name') if k in raw), '*'),
                     str(raw.get('how') or raw.get('agg') or raw.get('func') or ''))
    else:
        name, how = str(raw), ''
        if fold(name) not in map(fold, table.names):
            name, _, how = name.replace('：', ':').rpartition(':')
            if not name:
                name, how = how, ''
    if name in ('*', '行数', '记录数', 'count', '计数', '数量') and fold(name) not in map(fold, table.names):
        return Measure('*', 'count')
    name, how = table.names[table.index(name)], how.strip().lower()
    if how and how not in HOW:
        raise DataError(f'Unknown calculation "{how}". Use sum, avg, count, distinct, max, min, median or std')
    column = table.column(name)
    how = HOW[how] if how else ('sum' if column.role == 'measure' else 'avg' if column.role == 'rate' else 'count')
    if how not in ('count', 'distinct') and column.kind != 'number':
        raise DataError(f'{name} holds {column.kind} values, so only count and distinct are possible')
    return Measure(name, how)


EMPTY = '(空)'


def bucket(value, key, kind):
    """(order, label, low, high): the group of a value. low and high bound a span, else both are None."""
    if key.unit:
        number = comparable(value, 'date') if not blank(value) else None
        if number is None:
            return (9e9, EMPTY, None, None)
        when = moment(number)
        if key.unit == 'weekday':
            return (when.weekday(), '周' + '一二三四五六日'[when.weekday()], None, None)
        if key.unit == 'day':
            low, label = datetime(when.year, when.month, when.day), when.strftime('%Y-%m-%d')
            high = low + timedelta(days=1)
        elif key.unit == 'week':
            low = datetime(when.year, when.month, when.day) - timedelta(days=when.weekday())
            high, label = low + timedelta(days=7), low.strftime('%Y-%m-%d') + '周'
        else:
            size = {'month': 1, 'quarter': 3, 'year': 12}[key.unit]
            first = (when.month - 1) // size * size + 1
            low = datetime(when.year, first, 1)
            high = moment(_add_months(serial(low), size))
            label = {'month': f'{when.year}-{when.month:02d}', 'quarter': f'{when.year}Q{(when.month + 2) // 3}',
                     'year': str(when.year)}[key.unit]
        return (serial(low), label, serial(low), serial(high))
    if key.step:
        number = to_number(value) if not blank(value) else None
        if number is None:
            return (9e18, EMPTY, None, None)
        low = math.floor(round(number / key.step, 9)) * key.step
        low, high = (round(x, 10) for x in (low, low + key.step))
        return (low, f'{show(low).replace(",", "")}-{show(high).replace(",", "")}', low, high)
    if blank(value):
        return (9e18, EMPTY, None, None)
    if kind in ('number', 'date'):
        number = comparable(value, kind)
        if number is not None:
            return (number, show(number, kind) if kind == 'date' else number, None, None)
    return (0, show(value), None, None)


def calculate(values, how):
    there = [v for v in values if not blank(v)]
    if how == 'count':
        return len(there)
    if how == 'distinct':
        return len({fold(v) for v in there})
    numbers = [v for v in map(to_number, there) if v is not None]
    if not numbers:
        return 0 if how == 'sum' else None
    if how == 'sum':
        return clean_float(math.fsum(numbers))
    if how == 'std':
        return statistics.stdev(numbers) if len(numbers) > 1 else 0
    return clean_float({'avg': statistics.fmean, 'max': max, 'min': min, 'median': statistics.median}[how](numbers))


def clean_float(number):
    return (int(number) if isinstance(number, float) and number.is_integer() and abs(number) < 1e15
            else round(number, 10) if isinstance(number, float) else number)


@dataclass
class Summary:
    keys: list
    across: object
    measures: list
    groups: OrderedDict  # tuple of buckets -> row numbers
    columns: list  # buckets of `across`, or []
    cells: dict  # (group, column bucket or None, measure number) -> value
    whole: dict = field(default_factory=dict)  # measure number -> its sum over all groups, also those that `top` cut off
    cut: int = 0  # groups that were cut off
    per: object = None  # the key inside of which `top` counts

    def label(self, group):
        return [b[1] for b in group]

    def matrix(self):
        """Header and rows as plain values."""
        head = [k.title for k in self.keys]
        if self.columns:
            many = len(self.measures) > 1
            head += [f'{c[1]} {m.title}' if many else str(c[1]) for c in self.columns for m in self.measures]
            return head, [self.label(g) + [self.cells.get((g, c, i)) for c in self.columns
                                           for i in range(len(self.measures))] for g in self.groups]
        return (head + [m.title for m in self.measures],
                [self.label(g) + [self.cells[g, None, i] for i in range(len(self.measures))] for g in self.groups])


# "3月", "2025年第2季度": in the order of time
PERIOD = re.compile(r'(?:\d{2,4}\s*[年\-/.]\s*)?(?:第?\s*\d{1,2}\s*(?:月份?|季度?|周|天|日|号|期)|Q[1-4])|\d{4}\s*年', re.I)


def summarize(table, rows, values=(), cols=None, *, where=None, any_of=False, sort=None, top=None, others=False, per=None):
    """Group the rows. `sort`: 'desc'/'asc' by the first value, or 'key'. `top` keeps the largest groups, with `per`
    the largest ones inside every value of that column."""
    keys = [key_of(raw, table) for raw in (rows if isinstance(rows, (list, tuple)) else [rows]) if raw]
    if not keys:
        raise DataError('Say which column to group by: "rows":["地区"]')
    across = key_of(cols[0] if isinstance(cols, (list, tuple)) else cols, table) if cols else None
    wanted = ([measure_of(raw, table) for raw in (values if isinstance(values, (list, tuple)) else [values]) if raw]
              or [Measure('*', 'count')])
    picked = [r for r in select(table, where, any_of) if not all(map(blank, table.rows[r]))]
    at = [(table.index(k.column), k, table.column(k.column).kind) for k in keys]
    found, columns, head_of = {}, {}, {}
    spelled = {}

    known = {}

    def group(value, key, kind):
        memo = key.column, key.unit, key.step, type(value), value
        if memo not in known:
            known[memo] = new_group(value, key, kind)
        return known[memo]

    def new_group(value, key, kind):
        made = bucket(value, key, kind)
        # "Apple" and "apple " are one group, named as it came first
        if isinstance(made[1], str) and made[2] is None and not key.unit:
            return spelled.setdefault((key.column, fold(made[1])), made)
        return made
    across_kind = table.column(across.column).kind if across else None
    for r in picked:
        row = table.rows[r]
        name = tuple(group(row[i], key, kind) for i, key, kind in at)
        found.setdefault(name, []).append(r)
        if across:
            i = table.index(across.column)
            head_of[r] = group(row[i], across, across_kind)
            columns[head_of[r]] = True
    where_is = [None if m.column == '*' else table.index(m.column) for m in wanted]

    def value(numbers, n):
        return (len(numbers) if where_is[n] is None
                else calculate([table.rows[r][where_is[n]] for r in numbers], wanted[n].how))
    sort, by = sort_of(sort, keys, wanted)
    main = {name: value(numbers, by) for name, numbers in found.items()}
    timed = (any(k.unit or k.step for k in keys)
             or all(isinstance(b[1], (int, float)) for name in found for b in name[:1]))
    timed = timed or bool(found) and all(isinstance(name[0][1], str) and PERIOD.fullmatch(name[0][1].strip())
                                         for name in found)
    order = str(sort or ('key' if timed else 'desc')).lower()

    def natural(name):
        return tuple((b[0], natural_text(b[1])) for b in name)
    if order in ('key', 'key desc'):
        names = sorted(found, key=natural, reverse=order == 'key desc')
    else:
        names = sorted(sorted(found, key=natural), key=lambda n: (main[n] is None, main[n] or 0),
                       reverse=order not in ('asc', '升序', 'ascending'))
        if order in ('asc', '升序', 'ascending'):
            pass
    each, all_names = None, names
    if top and len(keys) > 1:
        if per is None:
            raise DataError(f'Say what "top" means here: "per":"{keys[0].column}" for the first {int(top)} in every {keys[0].column}, or "per":"all" for the first {int(top)} of all')
        if fold(per) not in ('all', '全部', '整体', '总体'):
            each = next((n for n, k in enumerate(keys) if fold(k.column) == fold(table.names[table.index(per)])), None)
            if each is None or others:
                raise DataError('"per" is one of the columns in "rows", and works without "others"')
    elif per is not None and (not top or fold(per) not in ('all', '全部', '整体', '总体')):
        raise DataError('"per" needs "top" and two columns in "rows", for example "rows":["部门","姓名"],"top":3,"per":"部门"')
    if each is not None:
        inside = {}
        for name in sorted(found, key=lambda n: (main[n] is None, -(main[n] or 0), natural(n))):
            inside.setdefault(name[each], []).append(name)
        # everybody who has as much as the last one that counts stays too
        chosen = [n for part in inside.values() for i, n in enumerate(part)
                  if i < int(top) or main[n] is not None and main[n] == main[part[int(top) - 1]]]
        blocks = {b: i for i, b in enumerate(sorted(inside, key=lambda b: (b[0], natural_text(b[1]))))}
        names = sorted(chosen, key=lambda n: blocks[n[each]])
    elif top and int(top) < len(names):
        ranked = sorted(found, key=lambda n: main[n] or 0, reverse=True)
        keep = set(ranked[:int(top)])
        rest = [r for name in names if name not in keep for r in found[name]]
        names = [name for name in names if name in keep]
        if others and rest:
            other = tuple((9e18, '其他' if n == 0 else '', None, None) for n in range(len(keys)))
            found[other] = rest
            names.append(other)
    folded = any(name[0][1] == '其他' and name[0][0] == 9e18 and name[0][2] is None for name in names)
    ordered = OrderedDict((name, found[name]) for name in names)
    heads = sorted(columns, key=lambda b: (b[0], natural_text(b[1])))
    cells = {}
    for name, numbers in ordered.items():
        parts = {}
        for r in numbers if across else ():
            parts.setdefault(head_of[r], []).append(r)
        for n in range(len(wanted)):
            if across:
                for head in heads:
                    both = parts.get(head)
                    cells[name, head, n] = (value(both, n) if both
                                            else (0 if wanted[n].how in ('sum', 'count', 'distinct') else None))
            else:
                cells[name, None, n] = value(numbers, n)
    cut = 0 if folded else len(all_names) - len(ordered)
    whole = {n: clean_float(math.fsum(v for name in all_names if (v := value(found[name], n)) is not None))
             for n, m in enumerate(wanted) if m.how in ('sum', 'count')} if cut else {}
    return Summary(keys, across, wanted, ordered, heads, cells, whole, cut, keys[each] if each is not None else None)


def sort_of(sort, keys, wanted):
    """('key', 'key desc', 'asc', 'desc' or None, number of the value) from what a request says: "desc", "日期:month", ["销售额:sum desc"]."""
    if isinstance(sort, (list, tuple)):
        sort = sort[0] if sort else None
    if isinstance(sort, dict):
        sort = f'{sort.get("by") or sort.get("col") or sort.get("column") or ""} {sort.get("order") or sort.get("dir") or ""}'
    text = str(sort or '').strip()
    down = re.search(r'\s*(?:desc(?:ending)?|降序|从大到小)\s*$', text, re.I)
    up = re.search(r'\s*(?:asc(?:ending)?|升序|从小到大)\s*$', text, re.I)
    name = fold(re.split(r'[:：（(]', text[:(down or up).start()] if down or up else text)[0])
    if not name:
        return ('desc' if down else 'asc' if up else None), 0
    if name in ('key', '名称', 'name', 'label') or any(name == fold(k.column) for k in keys):
        return ('key desc' if down else 'key'), 0
    at = next((n for n, m in enumerate(wanted) if m.column != '*' and name.startswith(fold(m.column))), 0)
    return ('asc' if up else 'desc'), at


def natural_text(value):
    """Sort 第2 before 第10."""
    return [(0, int(part), '') if part.isdigit() else (1, 0, part) for part in re.split(r'(\d+)', str(value)) if part]


# -- statistics -----------------------------------------------------------------------------------------
def quartiles(numbers):
    ordered = sorted(numbers)

    def at(share):
        place = (len(ordered) - 1) * share
        low = math.floor(place)
        return ordered[low] + (ordered[min(low + 1, len(ordered) - 1)] - ordered[low]) * (place - low)
    return at(.25), at(.5), at(.75)


def outliers(numbers):
    """The limits outside of which a value is unusual (1.5 times the middle half), and how many are outside."""
    if len(numbers) < 8:
        return None
    low, _, high = quartiles(numbers)
    reach = 1.5 * (high - low)
    if not reach:
        return None
    return low - reach, high + reach, sum(v < low - reach or v > high + reach for v in numbers)


def correlation(a, b):
    pairs = [(x, y) for x, y in zip(a, b) if x is not None and y is not None]
    if len(pairs) < 8:
        return None
    xs, ys = zip(*pairs)
    try:
        return statistics.correlation(xs, ys)
    except statistics.StatisticsError:
        return None


def histogram(numbers, bins=None):
    """[(low, high, count)] with round limits."""
    low, high = min(numbers), max(numbers)
    if low == high:
        return [(low, high, len(numbers))]
    count = int(bins or min(20, max(5, math.ceil(math.log2(len(numbers)) + 1))))
    raw = (high - low) / count
    size = 10 ** math.floor(math.log10(raw))
    step = next(size * f for f in (1, 2, 2.5, 5, 10) if size * f >= raw * .999)
    if all(float(v).is_integer() for v in numbers):
        step = max(1, math.ceil(step))
    first = math.floor(low / step) * step
    edges = [first]
    while edges[-1] <= high:
        edges.append(round(edges[-1] + step, 10))
    counts = [0] * (len(edges) - 1)
    for v in numbers:
        place = min(int((v - first) / step + 1e-9), len(counts) - 1)
        counts[place] += 1
    return [(clean_float(float(a)), clean_float(float(b)), n) for a, b, n in zip(edges, edges[1:], counts)]


def numbers_of(table, name):
    return [None if blank(v) else to_number(v) for v in table.values(name)]


def issues(table):
    """What is wrong with the data: [(kind, column, how many, words for the user)]."""
    out, total = [], len(table.rows)
    empty = sum(all(blank(v) for v in row) for row in table.rows)
    if empty:
        out.append(('empty rows', '', empty, f'{empty} 个空行'))
    same, sides = lru_cache(maxsize=1 << 17)(lambda kind, v: fold(show(v))), []
    pure = []
    for i in range(len(table.names)):
        values = [row[i] for row in table.rows]
        pure.append(set(map(type, values)) <= {int, float, type(None)})
        sides.append(values if pure[-1] else [same(type(v), v) for v in values])
    count = Counter(key for key in zip(*sides) if any(v is not None and v != '' for v in key))
    again = sum(n - 1 for n in count.values() if n > 1)
    if again:
        out.append(('duplicates', '', again, f'{again} 行与别的行完全重复'))
    from reports import totals_inside
    inside = len(totals_inside(table))
    if inside:
        out.append(('totals inside', '', inside, f'数据中间夹着 {inside} 行合计或小计'))
    for i, column in enumerate(table.columns):
        values = [row[i] for row in table.rows]
        if pure[i]:  # the checks below are for texts; an error of a formula comes as a certain number
            values = [v for v in values if v in ERRORS] or values
        missing = total - column.filled - empty
        if missing > 0 and column.filled:
            out.append(('missing', column.name, missing, f'「{column.name}」有 {missing} 个空格'))
        if (column.odd and column.kind in ('number', 'date')
                and (column.kind == 'number' or any(is_number(v) for v in values) or column.odd == column.filled)):
            out.append(('stored as text', column.name, column.odd,
                        f'「{column.name}」有 {column.odd} 个{"日期" if column.kind == "date" else "数字"}存成了文本'))
        spaces = 0 if pure[i] else sum(isinstance(v, str) and v != v.strip() and bool(v.strip()) for v in values)
        if spaces:
            out.append(('spaces', column.name, spaces, f'「{column.name}」有 {spaces} 个值前后带空格'))
        errors = 0 if pure[i] and values and values[0] not in ERRORS else sum(is_error(v) for v in values)
        if errors:
            out.append(('errors', column.name, errors, f'「{column.name}」有 {errors} 个公式错误'))
        if column.kind in ('number', 'date') and not pure[i]:
            strange = sum(not blank(v) and comparable(v, column.kind) is None for v in values) - errors
            if strange > 0:
                out.append(('not a ' + column.kind, column.name, strange,
                            f'「{column.name}」有 {strange} 个值不是{"日期" if column.kind == "date" else "数字"}'))
        if column.role in ('measure', 'rate'):
            found = outliers([v for v in map(to_number, values) if v is not None])
            if found and found[2]:
                out.append(('outliers', column.name, found[2],
                            f'「{column.name}」有 {found[2]} 个明显偏大或偏小的值（正常约在 {show(found[0])} 到 {show(found[1])}）'))
        if column.role == 'group' and column.kind == 'text':
            spellings = {}
            for v in values:
                if not blank(v):
                    spellings.setdefault(fold(v), set()).add(str(v).strip())
            varied = [sorted(s) for s in spellings.values() if len(s) > 1]
            if varied:
                out.append(('spellings', column.name, len(varied),
                            f'「{column.name}」同一个名称有不同写法：' + '；'.join('、'.join(v[:3]) for v in varied[:3])))
    return out


ERRORS = {-2146826281: '#DIV/0!', -2146826246: '#N/A', -2146826259: '#NAME?', -2146826288: '#NULL!',
          -2146826252: '#NUM!', -2146826265: '#REF!', -2146826273: '#VALUE!',
          -2146826245: '#GETTING_DATA', -2146826243: '#SPILL!', -2146826238: '#CALC!'}


_ALL = re.compile(r'^(?:合计|总计|小计|汇总|全部|total|sum)', re.I)


def below(values):
    """For every point of a line: whether its number stands clear of the line underneath it instead of above."""
    out = []
    for i, v in enumerate(values):
        near = [n for n in (values[i - 1] if i else None, values[i + 1] if i + 1 < len(values) else None)
                if is_number(n)]
        out.append(bool(is_number(v) and near and v < sum(near) / len(near)))
    return out


def claims(texts, grids):
    """Sentences like "电脑毛利率最低" that the tables next to them contradict: [what is wrong]."""
    facts = {}
    for grid in grids:
        rows = [list(r) for r in grid if isinstance(r, (list, tuple)) and len(r) > 1]
        if len(rows) < 3:
            continue
        head = [re.sub(r'[（(].*?[)）]', '', str(h if h is not None else '')).strip() for h in rows[0]]
        body = [r for r in rows[1:] if str(r[0] or '').strip() and not _ALL.match(str(r[0]).strip())]
        for c, name in enumerate(head[1:], 1):
            got = [(v, str(r[0]).strip(), r[c]) for r in body if c < len(r) and (v := to_number(r[c])) is not None]
            if len(name) < 2 or len(got) < 2 or len({g[1] for g in got}) < len(got):
                continue
            top, low = max(got, key=lambda g: g[0]), min(got, key=lambda g: g[0])
            for v, who, _ in got:
                facts.setdefault((who, name), []).append((v == top[0], v == low[0], top, low))
    out = []
    for text in map(str, texts):
        for (who, name), seen in facts.items():
            if who not in text or name not in text:
                continue
            e, n = (r'(?<!\d)' if who[0].isdigit() else '') + re.escape(who), re.escape(name)
            for hit in re.finditer(rf'(?:{e}(?:的|地区|产品|品类)?{n}|{n}[^，。；、,;|/]{{0,4}}?{e})(?:为|是)?最(高|大|多|低|小|少)(?!的)',
                                   text):
                high = hit[1] in '高大多'
                if not any(s[0 if high else 1] for s in seen):
                    right = seen[0][2 if high else 3]
                    told = f'"{hit[0]}" is wrong: by the table it is {right[1]} ({right[2]})'
                    if told not in out:
                        out.append(told)
    return out[:6]


def is_error(value):
    return (isinstance(value, int) and not isinstance(value, bool) and value in ERRORS
            or isinstance(value, str) and value in ERRORS.values())


# -- cleaning and joining ---------------------------------------------------------------------------------
def tidy_rows(table, *, duplicates=True, key=None, fill=None, drop_missing=None):
    """(rows, report): trimmed, numbers and dates as such, no empty, repeated or total rows, one spelling per name."""
    done, rows = Counter(), []
    fill = {table.names[table.index(k)]: v for k, v in (fill or {}).items()}
    needed = [table.index(n) for n in _as_list(drop_missing)]
    spelling = {}
    for i, column in enumerate(table.columns):
        if column.role == 'group' and column.kind == 'text':
            count = {}
            for row in table.rows:
                if isinstance(row[i], str) and row[i].strip():
                    count.setdefault(fold(row[i]), Counter())[re.sub(r'\s+', ' ', row[i]).strip()] += 1
            spelling[i] = {k: c.most_common(1)[0][0] for k, c in count.items()}
    for row in table.rows:
        if all(blank(v) for v in row):
            done['空行'] += 1
            continue
        if any(isinstance(v, str) and TOTAL.match(v) for v in row[:3]):
            done['夹在中间的合计行'] += 1
            continue
        new = []
        for i, value in enumerate(row):
            column = table.columns[i]
            if is_error(value):
                done['公式错误清空'] += 1
                value = None
            if isinstance(value, str):
                trimmed = re.sub(r'[\s\u200b\ufeff]+', ' ', value).strip()
                better = (to_number(trimmed) if column.kind == 'number' else to_date(trimmed) if column.kind == 'date'
                          else None)
                if better is not None:
                    done['文本转成数字' if column.kind == 'number' else '文本转成日期'] += 1
                    value = better
                else:
                    trimmed = spelling.get(i, {}).get(fold(trimmed), trimmed)
                    done['空格或写法统一'] += trimmed != value and bool(trimmed)
                    value = trimmed or None
            new.append(value)
        rows.append(new)
    for i, column in enumerate(table.columns):
        how = fill.get(column.name)
        if how is None:
            continue
        there = [row[i] for row in rows if not blank(row[i])]
        numbers = [v for v in there if is_number(v)]
        before = None
        for row in rows:
            if blank(row[i]):
                word = str(how).lower()
                value = (clean_float(statistics.fmean(numbers)) if word in ('mean', 'avg', '平均', '平均值') and numbers
                         else
                    clean_float(statistics.median(numbers)) if word in ('median', '中位数') and numbers else
                    Counter(there).most_common(1)[0][0] if word in ('mode', '众数') and there else
                    before if word in ('previous', 'ffill', '上一行', '向下填充') else how)
                if value is not None:
                    row[i] = value
                    done['补上空格'] += 1
            before = row[i]
    if needed:
        kept = [row for row in rows if not any(blank(row[i]) for i in needed)]
        done['缺关键列的行'] += len(rows) - len(kept)
        rows = kept
    if duplicates:
        at = [table.index(n) for n in _as_list(key)] or range(len(table.names))
        seen, kept = set(), []
        for row in rows:
            mark = tuple(fold(row[i]) for i in at)
            if mark in seen and any(not blank(m) for m in mark):
                done['重复行'] += 1
            else:
                seen.add(mark)
                kept.append(row)
        rows = kept
    return rows, {k: v for k, v in done.items() if v}


def join(left, right, on, right_on=None, take=None, keep='left'):
    """Add columns of `right` to `left` by a key, like a lookup. Returns (names, rows, facts)."""
    a = [left.index(n) for n in _as_list(on)]
    b = [right.index(n) for n in _as_list(right_on if right_on else on)]
    if not a or len(a) != len(b):
        raise DataError('Say which columns belong together: "on":"客户编号", or "on" and "right_on" when the names differ')
    picked = [right.index(n) for n in _as_list(take)] or [i for i in range(len(right.names)) if i not in b]

    def mark(row, at):
        def one(v):
            number = to_number(v) if isinstance(v, str) and not re.match(r'\s*0\d', v) else v if is_number(v) else None
            return number if number is not None else fold(v)
        return tuple(None if blank(row[i]) else one(row[i]) for i in at)
    where, twice = {}, 0
    for row in right.rows:
        m = mark(row, b)
        if all(v is None for v in m):
            continue
        if m in where:
            twice += 1
        else:
            where[m] = row
    names = list(left.names)
    for i in picked:
        name = right.names[i]
        while name in names:
            name += '_2'
        names.append(name)
    rows, missed, used = [], [], set()
    for row in left.rows:
        m = mark(row, a)
        match = where.get(m)
        if match is None:
            missed.append(' / '.join(show(row[i]) for i in a))
            if keep == 'inner':
                continue
        else:
            used.add(m)
        rows.append(list(row) + [match[i] if match else None for i in picked])
    if keep == 'outer':
        for m, row in where.items():
            if m not in used:
                rows.append([row[b[a.index(i)]] if i in a else None for i in range(len(left.names))]
                            + [row[i] for i in picked])
    return names, rows, {'matched': len(left.rows) - len(missed), 'missed': missed, 'repeated': twice,
                         'unused': len(where) - len(used)}


def compare(left, right, on, columns=None):
    """Differences of two tables by a key: (names, rows, facts), one row per changed value or missing row."""
    keys = _as_list(on)
    if not keys:
        same = [c.name for c in left.columns if c.role == 'id' and fold(c.name) in map(fold, right.names)]
        if not same:
            raise DataError('Say which column identifies a row: "on":"编号"')
        keys = same[:1]
    a, b = [left.index(k) for k in keys], [right.index(k) for k in keys]
    shared = [(i, right.index(n)) for i, n in enumerate(left.names) if i not in a and fold(n) in map(fold, right.names)]
    if columns:
        wanted = {left.index(n) for n in _as_list(columns)}
        shared = [pair for pair in shared if pair[0] in wanted]

    def value(v, column):
        if blank(v):
            return None
        if column.kind == 'date':
            v = to_date(v) if to_date(v) is not None else v
        number = to_number(v)
        return round(number, 9) if number is not None and column.kind in ('number', 'date') else fold(v)

    def listed(table, at):
        out, twice = {}, 0
        for row in table.rows:
            key = tuple(value(row[i], table.columns[i]) for i in at)
            if all(k is None for k in key):
                continue
            twice += key in out
            out.setdefault(key, row)
        return out, twice
    (one, x), (two, y) = listed(left, a), listed(right, b)
    names = ['情况', *(left.names[i] for i in a), '列', left.where or 'A',
             (right.where or 'B') if right.where != left.where else 'B', '差额']
    rows, facts = [], dict(same=0, changed=0, left=0, right=0, twice=x + y)
    for key, row in one.items():
        if (match := two.get(key)) is None:
            facts['left'] += 1
            continue
        differ = [(i, j) for i, j in shared if value(row[i], left.columns[i]) != value(match[j], right.columns[j])]
        facts['changed' if differ else 'same'] += 1
        for i, j in differ:
            old, new, dated = row[i], match[j], left.columns[i].kind == 'date'
            p, q = to_number(old), to_number(new)
            rows.append(['有变化', *(row[k] for k in a), left.names[i], show(old, 'date') if dated else old,
                         show(new, 'date') if dated else new,
                         round(p - q, 9) if p is not None and q is not None and left.columns[i].kind == 'number'
                         else None])
    rows += [[f'只在 {names[-3]}', *(row[i] for i in a), None, None, None, None]
             for key, row in one.items() if key not in two]
    for key, row in two.items():
        if key not in one:
            facts['right'] += 1
            rows.append([f'只在 {names[-2]}', *(row[i] for i in b), None, None, None, None])
    return names, rows, facts


# -- text files -----------------------------------------------------------------------------------------
def decode(data):
    """The text of a file from any of the encodings that Chinese, Japanese and Western programs write."""
    if data.startswith((b'\xff\xfe', b'\xfe\xff')):
        return data.decode('utf-16')
    for name in ('utf-8-sig', 'gb18030', 'cp932'):
        try:
            text = data.decode(name)
        except UnicodeDecodeError:
            continue
        if (name == 'gb18030' and re.search(r'[\u3040-\u30ff]', data.decode('cp932', 'ignore'))
                and not re.search(r'[\u3040-\u30ff]', text)):
            try:
                other = data.decode('cp932')
            except UnicodeDecodeError:
                return text
            if len(re.findall(r'[\u3040-\u30ff]', other)) > .1 * len(other):
                return other
        return text
    return data.decode('utf-8', 'replace')


def parse_text(text):
    """Rows of a CSV, TSV or similar text. Numbers become numbers, codes with leading zeros stay as they are."""
    import csv
    import io
    lines = text.lstrip('\ufeff').splitlines()
    sample = '\n'.join(lines[:30])
    split = max('\t,;|', key=lambda c: (min((line.count(c) for line in lines[:30] if line.strip()), default=0),
                                        sample.count(c)))
    rows = ([[plain_value(cell) for cell in row] for row in csv.reader(io.StringIO('\n'.join(lines)), delimiter=split)]
            if sample.count(split) else [[line] for line in lines])
    wide = max(map(len, rows), default=0)
    return [row + [None] * (wide - len(row)) for row in rows]


def plain_value(cell):
    text = cell.strip()
    if not text:
        return None
    if text[0] not in '-0123456789':
        return cell
    if re.fullmatch(r'-?(?:0|[1-9]\d{0,14})(?:\.\d+)?', text):
        return float(text) if '.' in text else int(text)
    return cell


# -- what the numbers say -------------------------------------------------------------------------------
def findings(table, main, dims, time_key=None):
    """Sentences for the user, each one calculated here. They describe the data and claim no causes."""
    out, how = [], 'avg' if table.column(main).role == 'rate' else 'sum'
    numbers = [v for v in numbers_of(table, main) if v is not None]
    if not numbers:
        return out
    word = '合计' if how == 'sum' else '平均'
    out.append(f'共 {len(table.rows):,} 行数据，{main}{word} {show(calculate(numbers, how))}，单行平均 {show(statistics.fmean(numbers))}，中位数 {show(statistics.median(numbers))}。')
    if time_key:
        line = summarize(table, [time_key], [{'col': main, 'how': how}], sort='key')
        points = [(b[0][1], line.cells[b, None, 0])
                  for b in line.groups if b[0][1] != EMPTY and line.cells[b, None, 0] is not None]
        if len(points) >= 3:
            best, worst = max(points, key=lambda p: p[1]), min(points, key=lambda p: p[1])
            out.append(f'按时间看，{best[0]} 最高（{show(best[1])}），{worst[0]} 最低（{show(worst[1])}）。')
            (a, x), (b, y) = points[-2:]
            if x > 0:
                out.append(f'最近一期 {b} 是 {show(y)}，比上一期 {a} {"增加" if y >= x else "减少"} {abs(y - x) / x:.1%}（最后一期的数据可能还不完整）。')
    for dim in dims[:3]:
        line = summarize(table, [dim], [{'col': main, 'how': how}])
        points = [(b[0][1], line.cells[b, None, 0] or 0) for b in line.groups]
        total = sum(v for _, v in points)
        if len(points) < 2:
            continue
        first, last = points[0], points[-1]
        if how == 'sum' and total > 0 and all(v >= 0 for _, v in points):
            text = f'按{dim}看，{first[0]} 最高，占 {first[1] / total:.1%}；{last[0]} 最低，占 {last[1] / total:.1%}。'
            if len(points) >= 8:
                run, n = 0, 0
                for _, v in points:
                    run, n = run + v, n + 1
                    if run >= .8 * total:
                        break
                text += f'前 {n} 个{dim}（共 {len(points)} 个）贡献了 {run / total:.0%}。'
        else:
            text = f'按{dim}看，{first[0]} 最高（{show(first[1])}），{last[0]} 最低（{show(last[1])}）。'
        out.append(text)
    others = [c.name for c in measures(table) if c.name != main][:6]
    base = numbers_of(table, main)
    related = [(name, r) for name in others
               if (r := correlation(base, numbers_of(table, name))) is not None and abs(r) >= .5]
    if related:
        name, r = max(related, key=lambda p: abs(p[1]))
        out.append(f'{main}和{name}{"同向" if r > 0 else "反向"}变化较明显（相关系数 {r:.2f}），这只说明一起变化，不等于因果。')
    return out
