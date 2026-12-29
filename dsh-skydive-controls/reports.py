"""Reports the way people make them: a title, a line with the unit, header rows over each other, merged cells, subtotals.

`heading` finds the names of the columns in such a sheet, `flatten` makes the plain list behind it and adds the rows up to see
whether the totals of the report are right. Plain Python on plain values, like tables.py.
"""
from dataclasses import dataclass, field
import math
import re

import tables
from tables import DataError, blank, fold, is_number, show

_META = re.compile(r'\s*[^:：\d]{1,12}[:：].{0,60}', re.S)
# "编制单位：财务部" and "单位：某某公司" name an office, so only words that measure something count
_UNIT = re.compile(r'(?<![制报填主])单位\s*[:：]\s*((?:人民币|RMB)?\s*(?:[十百千万亿]{0,2}\s*(?:美元|港元|港币|欧元|日元|元|件|个|人次|人|台|套|辆|吨|箱|次|小时|天|平方米|米|公斤|千克|升|度)|%|kg|㎡|USD|CNY|RMB)(?:/\w{1,4})?)', re.I)
_UNITS_BELOW = re.compile(r'\s*(?:[（(]\s*[^（()）\d]{1,8}\s*[)）]|%|[百千万亿]?元|件|个|人|台|吨|天|次)\s*')
_FOOT = re.compile(r'\s*(?:注|备注|说明|附注|制表|填表|审核|复核|审批|负责人|经办|打印|数据来源|来源)[^:：]{0,6}[:：]')
_SUM = re.compile(r'(?:小\s*计|合\s*计|总\s*计|累\s*计|共\s*计|汇\s*总)\s*[:：]?\s*$')
MOST_LEVELS = 4


@dataclass
class Heading:
    first: int  # the row of the block where the names begin
    rows: int
    names: list
    words: list = field(default_factory=list)  # title, unit and the like above


def unit_in(words):
    return next((found[1] for w in words if (found := _UNIT.search(str(w)))), '')


def is_foot(row):
    """A note under the table: 制表人：…, 注：…"""
    cells = [v for v in row if not blank(v)]
    return bool(cells) and len(cells) <= 4 and not any(is_number(v) for v in cells) and bool(_FOOT.match(str(cells[0])))


def _years(row, used):
    """2024 | 2025 | 2024 | 2025 below 收入 and 利润, with nothing below 部门."""
    there = [row[c] for c in used if not blank(row[c])]
    return (len(there) > 1 and blank(row[used[0]])
            and all(isinstance(v, str) or is_number(v) and 1900 <= v <= 2100 and float(v).is_integer() for v in there))


def heading(block, merged=None):
    """The names of the columns when they do not simply stand in the first row. None for a plain list.

    `merged` tells for a cell of the block the area it belongs to: {(row, column): (top, left, bottom, right)}, the ends included."""
    merged = merged or {}
    width = max(map(len, block), default=0)
    used = [c for c in range(width) if any(not blank(row[c]) for row in block)]
    if len(block) < 3 or len(used) < 2:
        return None
    at, words = 0, []
    while at < min(8, len(block) - 2):
        cells = [(c, v) for c, v in enumerate(block[at]) if not blank(v)]
        about = bool(cells) and all(isinstance(v, str) and _META.fullmatch(v) for _, v in cells)
        alone = False
        if len(cells) == 1 and len(used) >= 3 and isinstance(cells[0][1], str):
            c = cells[0][0]
            area = merged.get((at, c))
            alone = (area[3] - area[1] + 1 >= .8 * len(used) if area and area[3] > area[1]
                     else c == used[0] or all(not blank(block[at + 1][x]) for x in used))
        if cells and not about and not alone:
            break
        words += [str(v).strip() for _, v in cells]
        at += 1
    if not tables._headerish(block[at]):
        return None
    deep = max((area[2] - at + 1 for (r, _), area in merged.items() if r == at == area[0] and area[2] > at), default=0)
    levels = 1
    if deep and at + deep < len(block):
        levels = min(deep, MOST_LEVELS)
    else:
        while levels < MOST_LEVELS and at + levels < len(block) - 1:
            last, below = block[at + levels - 1], block[at + levels]
            if not any(blank(last[c]) and not blank(below[c]) for c in used) or not (tables._headerish(below) or _years(below, used)):
                break
            levels += 1
        # a list of texts with a column that has no name: the row below is data
        if levels > 1 and tables._headerish(block[at + levels]):
            levels = 1
    units = levels and at + levels < len(block) - 1 and [v for v in block[at + levels] if not blank(v)]
    units = block[at + levels] if units and all(isinstance(v, str) and _UNITS_BELOW.fullmatch(v) for v in units) else None
    if not at and levels == 1 and not units:
        return None
    lines = []
    for level in range(levels):
        line, group = [], ''
        for c in range(width):
            value = block[at + level][c]
            area = merged.get((at + level, c))
            if not blank(value):
                group = tables.title(value)
                line.append(group)
            elif area:
                line.append(tables.title(block[area[0]][area[1]]))
            elif level < levels - 1 and any(not blank(block[at + n][c]) for n in range(level + 1, levels)):
                # a group goes on over the empty cells beside it, but not beyond the group above it
                line.append(group if not level or lines[level - 1][c] == lines[level - 1][c - 1] else '')
            else:
                group = ''
                line.append('')
        lines.append(line)
    names = []
    for c in range(width):
        parts = []
        for line in lines:
            if line[c] and line[c] not in parts:
                parts.append(re.sub(r'\s+', ' ', line[c]).strip())
        word = '' if units is None or blank(units[c]) else str(units[c]).strip().strip('()（）').strip()
        names.append('-'.join(parts) + (f'({word})' if word else ''))
    return Heading(at, levels + (units is not None), names, words)


# -- the plain list behind a report -------------------------------------------------------------------------
def label_columns(table):
    """The columns before the first figure: they name the rows."""
    first = next((i for i, c in enumerate(table.columns) if c.kind == 'number' and c.role in ('measure', 'rate')),
                 len(table.columns))
    return list(range(min(first, 6))) or [0]


def total_rows(table):
    """Numbers of the rows that are totals: 小计, 合计, 市场部小计. "数据汇总" is one only if 数据 names other rows too."""
    labels, words, names = label_columns(table), set(), set()
    texts = [{row[i] for row in table.rows if isinstance(row[i], str)} for i in labels]
    for text in set().union(*texts):
        if tables.TOTAL.match(text):
            words.add(text)
        else:
            names.add(fold(text))
    for text in set().union(*texts) - words:
        if len(text.strip()) <= 24 and (found := _SUM.search(text.strip())):
            before = fold(text.strip()[:found.start()].strip(' -_:：（('))
            if before in names or re.match(r'[小合总共]\s*计', found[0]) or _adds_up(table, labels, text, words):
                words.add(text)
    return {r for r, row in enumerate(table.rows) if any(isinstance(row[i], str) and row[i] in words for i in labels)} if words else set()


def _adds_up(table, labels, text, words):
    """Whether 一季度累计 or 数据汇总 is the sum of the rows above it: then it is a total, else a name like any other."""
    at = next(r for r, row in enumerate(table.rows) if any(row[i] == text for i in labels))
    measures = [i for i, c in enumerate(table.columns) if c.kind == 'number' and c.role == 'measure']
    told = [tables.to_number(table.rows[at][i]) for i in measures]
    if at < 2 or at > 5000 or not any(told):
        return False
    run, count = [0.0] * len(measures), 0
    for row in reversed(table.rows[:at]):
        if any(isinstance(row[i], str) and row[i] in words for i in labels):
            continue
        run, count = [a + (tables.to_number(row[i]) or 0) for a, i in zip(run, measures)], count + 1
        if count > 1 and all(abs(a - (b or 0)) <= .006 for a, b in zip(run, told)):
            return True
    return False


def totals_inside(table):
    return sorted(total_rows(table))


def needs_work(table):
    """Whether rows of this table are totals or stand under a merged or left-out name, so that it cannot be added up as it is."""
    if table.head > 1 or total_rows(table):
        return True
    labels = label_columns(table)
    if any(area[2] > area[0] and c not in table.figures for (r, c), area in table.merged.items() if r == area[0]):
        return True
    return table.layered and any(blank(row[i]) and any(not blank(v) for v in row) for i in labels[:-1] for row in table.rows)


def flatten(table):
    """(a new table with one row per record, what was done, which totals of the report are wrong)"""
    labels, figures, sums_in = label_columns(table), table.figures, total_rows(table)
    report = table.layered or bool(sums_in) and any(blank(row[labels[0]]) for row in table.rows)
    down = labels[:-1] if report else []
    rows, places, filled, totals, before = [], [], {}, [], [None] * len(table.names)
    for r, row in enumerate(table.rows):
        if all(blank(v) for v in row):
            continue
        place = table.top + 1 + r
        if r in sums_in:
            totals.append((row, place, len(rows)))
            continue
        new = list(row)
        for c, value in enumerate(row):
            if not blank(value):
                continue
            area = table.merged.get((r, c))
            source = None
            if area and area[2] > area[0] and c not in figures:
                source = table.rows[area[0]][area[1]] if 0 <= area[0] < len(table.rows) else None
            elif c in down and all(blank(row[x]) or fold(row[x]) == fold(before[x]) for x in labels[:labels.index(c)]):
                source = before[c]
            if not blank(source):
                new[c] = source
                filled[c] = filled.get(c, 0) + 1
        for c in labels:
            before[c] = new[c]
        rows.append(new)
        places.append(place)
    totals += [(row, place, len(rows)) for row, place in table.below]
    right, wrong = _judge(table, labels, rows, totals)
    told = []
    if totals:
        told.append(f'{len(totals)} total rows left out')
    if filled:
        told.append('names filled in below merged or empty cells: ' + ', '.join(f'{table.names[c]} {n}' for c, n in filled.items()))
    if right:
        told.append(f'{right} totals of the report agree with the rows' if wrong else f'all {right} totals of the report agree with the rows')
    if table.unit:
        told.append(f'the figures are in {table.unit}')
    flat = tables.Table(list(table.names), rows, table.top, table.left, table.head, 0, where=table.where, unit=table.unit, places=places)
    tables.describe(flat, {i for i, c in enumerate(table.columns) if c.kind == 'date'})
    return flat, told, wrong


def _judge(table, labels, rows, totals):
    """(how many totals are right, what is wrong). A total may stand below or above its rows, and may take in several
    smaller ones, so it is right when any stretch of rows that ends or begins at it adds up to it."""
    right, wrong, spots = 0, [], [at for _, _, at in totals]
    measures = [i for i, c in enumerate(table.columns) if c.kind == 'number' and c.role == 'measure']
    for n, (row, place, at) in enumerate(totals[:400]):
        parts = [(a, at) for a in dict.fromkeys([*reversed(spots[:n]), 0]) if a < at][:30]
        parts += [(at, b) for b in dict.fromkeys([*spots[n + 1:], len(rows)]) if b > at][:30]
        sets = [rows[a:b] for a, b in parts]
        named = {fold(_SUM.sub('', str(row[i])).strip(' -_:：')) for i in labels if isinstance(row[i], str)} - {''}
        own = [r for r in rows if any(fold(r[i]) in named for i in labels if not blank(r[i]))] if named else []
        if own:
            sets.insert(0, own)
        for i in measures:
            told = tables.to_number(row[i])
            sums = [math.fsum(v for r in part if (v := tables.to_number(r[i])) is not None) for part in sets if part]
            if told is None or not sums:
                continue
            if any(abs(told - s) <= max(.006 * max(1, len(rows)) ** .5, 1e-6 * abs(told)) for s in sums):
                right += 1
            else:
                wrong.append(f'row {place}, {table.names[i]}: the report says {show(told)}, the rows add up to {show(tables.clean_float(sums[0]))}')
    return right, wrong


_LEVEL = re.compile(r'\s*(?:其中|[一二三四五六七八九十]{1,3}\s*、|[（(]\s*[一二三四五六七八九十\d]{1,3}\s*[)）]|\d{1,2}(?:\.\d{1,2})*\s*[、.．])')


def levels(table):
    """A warning when rows of a statement hold the sum of the rows below them (一、营业收入 / 其中：主营), else ''."""
    if len(table.rows) > 2000:
        return ''
    i = label_columns(table)[0]
    if not any(isinstance(row[i], str) and _LEVEL.match(row[i]) for row in table.rows):
        return ''
    measures, found = [c for c, k in enumerate(table.columns) if k.kind == 'number' and k.role == 'measure'], []
    numbers = [[tables.to_number(row[c]) for c in measures] for row in table.rows]
    for r, line in enumerate(numbers[:-1]):
        if not any(line):
            continue
        run = [0.0] * len(measures)
        for below, more in enumerate(numbers[r + 1:r + 41], 1):
            run = [a + (b or 0) for a, b in zip(run, more)]
            if below > 1 and all(abs(a - (b or 0)) <= .006 for a, b in zip(run, line)):
                found.append(show(table.rows[r][i]).strip())
                break
    some = [show(row[i]).strip() for row in table.rows if isinstance(row[i], str) and row[i].strip().startswith('其中')]
    if not found and not some:
        return ''
    return (f'"{table.where}" has levels: ' + (f'{", ".join(found[:6])} already hold the rows below them' if found else f'"{some[0]}" is a part of the row above')
            + ', so a sum over all rows counts them twice. Name the rows that are meant with "where"')


# -- columns to rows ----------------------------------------------------------------------------------------
def unpivot(table, columns=None, keep=None, names=None, value='数值'):
    """One row per figure: 门店 | 1月 | 2月 becomes 门店 | 月份 | 数值. Two `names` split "1月-计划" in two columns."""
    picked = [table.index(n) for n in tables._as_list(columns)]
    if not picked:
        measures = [i for i, c in enumerate(table.columns) if c.kind == 'number' and c.role != 'id']
        spans = [i for i in measures if tables.PERIOD.match(str(table.names[i]).strip())]
        picked = spans if len(spans) > 1 else measures
    if len(picked) < 2:
        raise DataError('Say which columns become rows: "columns":["1月","2月","3月"]')
    stay = [table.index(n) for n in tables._as_list(keep)] or [i for i in range(len(table.names)) if i not in picked]
    if set(stay) & set(picked):
        raise DataError('A column can either stay or become rows, not both')
    titles = [str(table.names[i]) for i in picked]
    spans = all(tables.PERIOD.match(t.strip()) for t in titles)
    names = [str(n) for n in tables._as_list(names)] or (['期间'] if spans else ['项目'])
    parts = [t.split('-', len(names) - 1) for t in titles]
    if any(len(p) != len(names) for p in parts):
        raise DataError(f'{len(names)} names were given, but "{next(t for t, p in zip(titles, parts) if len(p) != len(names))}" has not as many parts between "-"')
    head = [table.names[i] for i in stay] + names + [value]
    if len(set(map(fold, head))) < len(head):
        raise DataError(f'Two columns would have the same name: {", ".join(map(str, head))}. Choose others with "names" and "value"')
    rows, empty = [], 0
    for row in table.rows:
        if all(blank(v) for v in row):
            continue
        for i, words in zip(picked, parts):
            if blank(row[i]):
                empty += 1
                continue
            rows.append([row[c] for c in stay] + list(words) + [row[i]])
    if not rows:
        raise DataError('These columns are empty')
    long = tables.Table(head, rows, 1, 0, 1, 0, where=table.where, unit=table.unit)
    return tables.describe(long, {n for n, i in enumerate(stay) if table.columns[i].kind == 'date'}), empty


def spread(table, rows, cols, value):
    """The way back: 门店 | 月份 | 数值 becomes 门店 | 1月 | 2月. Returns (names, rows, how many cells hold more than one record)."""
    keys, across, at = [table.index(n) for n in tables._as_list(rows)], table.index(cols), table.index(value)
    if not keys:
        keys = [i for i in range(len(table.names)) if i not in (across, at)]
    if across in keys or at in keys or across == at:
        raise DataError('"rows", "cols" and "value" must be different columns')
    kind, lines, heads = table.columns[across].kind, {}, {}
    for row in table.rows:
        if all(blank(v) for v in row):
            continue
        head = show(row[across], kind) if not blank(row[across]) else tables.EMPTY
        heads.setdefault(head, row[across])
        lines.setdefault(tuple(fold(show(row[i])) for i in keys), ([row[i] for i in keys], {}))[1].setdefault(head, []).append(row[at])
    if len(heads) > 300:
        raise DataError(f'"{table.names[across]}" has {len(heads)} different values, too many for columns')
    order = sorted(heads, key=lambda h: (0, tables.comparable(heads[h], kind), []) if kind in ('number', 'date')
                   and tables.comparable(heads[h], kind) is not None else (1, 0, tables.natural_text(h)))
    twice, out = 0, []
    for start, cells in lines.values():
        line = list(start)
        for head in order:
            there = [v for v in cells.get(head, ()) if not blank(v)]
            twice += len(there) > 1
            numbers = [tables.to_number(v) for v in there]
            line.append(None if not there else there[0] if len(there) == 1
                        else tables.clean_float(math.fsum(numbers)) if None not in numbers else '、'.join(dict.fromkeys(map(show, there))))
        out.append(line)
    return [table.names[i] for i in keys] + order, out, twice


# -- one period and the one before --------------------------------------------------------------------------
_NUMERAL = str.maketrans('一二三四五六七八九', '123456789')


def period(label):
    """(year or None, number, unit) of a text like 2025年3月, 3月, 2025Q2, 第二季度, or None."""
    text = re.sub(r'\s+', '', str(label)).translate(_NUMERAL)
    if found := re.fullmatch(r'(\d{4})年?', text):
        return None, int(found[1]), '年'
    found = re.fullmatch(r'(?:(\d{2,4})[年\-/.])?(?:第?(\d{1,2})(月|季|周|天|日|号|期)[份度]?|(\d{1,2}))', text)
    if found and (found[3] or found[1]):
        return int(found[1]) if found[1] else None, int(found[2] or found[4]), found[3] or '月'
    found = re.fullmatch(r'(?:(\d{4})[年\-/.]?)?Q([1-4])', text, re.I)
    return (int(found[1]) if found[1] else None, int(found[2]), '季') if found else None


def earlier(when, years=False):
    """The period before this one, or the same one a year before. None when there is none that is sure."""
    year, number, unit = when
    if unit == '年':
        return year, number - 1, unit
    if years:
        return (year - 1, number, unit) if year is not None else None
    if number > 1:
        return year, number - 1, unit
    most = {'月': 12, '季': 4}.get(unit)
    return (year - 1, most, unit) if most and year is not None else None
