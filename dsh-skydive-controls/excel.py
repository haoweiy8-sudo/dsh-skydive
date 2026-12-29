"""Work in Excel without the mouse: read, clean, filter, summarise, chart, relate, analyse and check whole tables.

Everything runs in the Excel the user sees, through its own interface. Results go to new sheets; the data they come from
stays as it is. What does change existing cells can be undone, and a saved workbook is copied before its first change.
"""
from dataclasses import replace
from datetime import datetime
import math
import os
from pathlib import Path
import re
import time

import accounts
import billing
import com
from com import OfficeError, rgb, tint
import graphs
import reports
import scanning
import reshape
import tables
from tables import DataError, blank, is_number, show, truthy

SERIES = ('#257de0', '#f47230', '#00b894', '#f2a600', '#ee7fac', '#008a17', '#6a4ce2', '#ec4647')
INK, SOFT, RULE, HEAD = '#191919', '#666666', '#e3e6ea', '#eaf2fd'
FONT = '微软雅黑'
MAX_CELLS = 3_000_000
ROWS_BACK, CELLS_BACK = 60, 600  # what `read` hands to the model at most
BAD_FORMULA = re.compile(r'\b(?:WEBSERVICE|FILTERXML|IMAGE|RTD|CALL|REGISTER(?:\.ID)?|EXEC|EVALUATE|SQL\.REQUEST|DDE\w*|HYPERLINK|PY)\s*\(|\|[^"]*!|https?:|\\\\', re.I)
MODERN = re.compile(r'\b(?:FILTER|UNIQUE|SORT|SORTBY|SEQUENCE|XLOOKUP|XMATCH|LET|LAMBDA|TEXTSPLIT|TEXTJOIN|VSTACK|HSTACK|TAKE|DROP|GROUPBY|PIVOTBY|BYROW|BYCOL|MAP)\s*\(', re.I)
KINDS = {'column': 'column', 'bar_v': 'column', '柱状图': 'column', '柱形图': 'column', '柱': 'column', 'bar': 'bar',
         '条形图': 'bar', '横向柱状图': 'bar', 'line': 'line', '折线图': 'line', '趋势图': 'line',
         'area': 'area', '面积图': 'area', 'pie': 'pie', '饼图': 'pie', 'doughnut': 'doughnut', 'donut': 'doughnut',
         '环形图': 'doughnut', '圆环图': 'doughnut', 'scatter': 'scatter', '散点图': 'scatter',
         'bubble': 'bubble', '气泡图': 'bubble', 'radar': 'radar', '雷达图': 'radar', 'stacked': 'stacked',
         '堆积柱状图': 'stacked', '堆叠柱状图': 'stacked', '堆积图': 'stacked', 'stacked100': 'stacked100',
         'percent': 'stacked100', '百分比堆积图': 'stacked100', 'stackedbar': 'stackedbar', 'stacked_bar': 'stackedbar',
         '堆积条形图': 'stackedbar', 'stackedarea': 'stackedarea', 'stacked_area': 'stackedarea',
         '堆积面积图': 'stackedarea', 'combo': 'combo', '组合图': 'combo', '双轴图': 'combo', 'pareto': 'pareto', '帕累托图': 'pareto',
         '帕累托': 'pareto', 'histogram': 'histogram', '直方图': 'histogram', '分布图': 'histogram',
         'waterfall': 'waterfall', '瀑布图': 'waterfall', 'funnel': 'funnel', '漏斗图': 'funnel', 'heatmap': 'heatmap',
         '热力图': 'heatmap', 'box': 'box', 'boxplot': 'box', '箱线图': 'box', '箱形图': 'box',
         'gantt': 'gantt', '甘特图': 'gantt', '': '', 'auto': '', '自动': ''}
XL = {'column': 51, 'stacked': 52, 'stacked100': 53, 'bar': 57, 'stackedbar': 58, 'line': 4, 'area': 1,
      'stackedarea': 76, 'pie': 5, 'doughnut': -4120, 'scatter': -4169, 'bubble': 15, 'radar': -4151}


def letters(number):
    out = ''
    while number:
        number, rest = divmod(number - 1, 26)
        out = chr(65 + rest) + out
    return out


def address(row, col, row2=None, col2=None, fixed=False):
    d = '$' if fixed else ''
    first = f'{d}{letters(col)}{d}{row}'
    return first if row2 is None else f'{first}:{d}{letters(col2)}{d}{row2}'


def quoted(sheet):
    return "'" + sheet.replace("'", "''") + "'!"


def formula(text):
    """A formula in the spelling Excel takes, or an error when it reaches out of the workbook."""
    text = str(text).strip()
    parts = text.split('"')
    parts[::2] = [p.translate(str.maketrans('，（）：；＝＋－＊／＜＞＆％！', ',():;=+-*/<>&%!')) for p in parts[::2]]
    text = '"'.join(parts)
    # without the texts inside: a bar calls a program (DDE), a path or a file name in brackets reads another file
    bare = '""'.join(text.split('"')[::2])
    if BAD_FORMULA.search(text) or re.search(r'\||[a-z]:\\|\[[^\]]*\.(?:xl\w+|csv|txt|ods)\]', bare, re.I):
        raise OfficeError('Formulas that call programs, web addresses or other files are not allowed')
    return text if text.startswith('=') else '=' + text


def plain(value):
    """A value from data, written so that Excel takes it as it is: a text stays a text and never becomes a formula or a date."""
    if isinstance(value, str) and re.match(r"[\s'=+\-@.\d(（￥¥$€£]|(?:true|false|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)", value, re.I):
        return "'" + value[:32000]
    return value[:32000] if isinstance(value, str) else value


def _cut(text, most):
    """Shortened with a mark, so that nobody takes a part for the whole; addresses stay whole."""
    return text if len(text) <= most + 1 or re.match(r'https?://', text) and len(text) <= 500 else text[:most] + '…'


_NEW_BOOK = re.compile(r'新(?:的|建)?\s*(?:一?个)?\s*(?:的)?\s*(?:excel|工作簿)|\bnew (?:excel|workbook)', re.I)
_CODE = re.compile(r'号$|号码|编码|代码|电话|手机|\bid$|\bno\.?$|\bcode$', re.I)


def typed(value):
    """A value as the model wrote it: numbers, dates and formulas in quotes mean what they look like."""
    if isinstance(value, dict):
        value = next((value[k] for k in ('formula', 'value', 'text') if k in value), None)
    if isinstance(value, (list, tuple)):
        raise OfficeError('"rows" must be a list of rows, each a list of plain values')
    if not isinstance(value, str):
        return value
    text = value.strip()
    if text.startswith('=') and len(text) > 1:
        return formula(text)
    if re.fullmatch(r'-?(?:0|[1-9]\d{0,14})(?:\.\d+)?', text):
        return float(text) if '.' in text else int(text)
    if re.fullmatch(r'-?(?:0|[1-9]\d*)(?:\.\d+)?%', text):
        return round(float(text[:-1]) / 100, 12)
    return plain(value)


def is_date_format(text):
    bare = re.sub(r'"[^"]*"|\[[^\]]*\]|\\.|general', '', str(text or ''), flags=re.I)
    return bool(re.search(r'[yd]|e(?![+-])', bare, re.I)
                or re.search(r'm', bare, re.I) and not re.search(r'h|s', bare, re.I))


def axis_format(biggest, source=''):
    if '%' in source:
        return '0%'
    if biggest >= 1e9:
        return r'[=0]0;0\.00,,"亿"'  # `\.`: charts do not know Excel's `!.`
    if biggest >= 1e5:
        return r'[=0]0;0\.0,"万"'
    return '#,##0' if biggest >= 10 else '0.0' if biggest >= 1 else '0.00'


SPANS = {'year': '每年', 'quarter': '每季度', 'month': '每月', 'week': '每周', 'day': '每天', 'weekday': '各星期', 'hour': '各时段'}


def heading(summary, share=False):
    """每月各产品的销售额合计"""
    words = ''.join(SPANS.get(k.unit) or f'各{k.title}' for k in (*summary.keys, *filter(None, [summary.across])))
    values = '、'.join(m.title for m in summary.measures[:3])
    return f'{words}的' + (values.removesuffix('合计') + '占比' if share else values)


class Excel(reshape.Reshaping, accounts.Accounting, billing.Billing):
    """What one task does in Excel. `permit(reason, detail)` asks the user; `words` is what the user has asked for."""

    def __init__(self, permit=lambda reason, detail: None, words=lambda: '', home=None, allowed=None, outputs=None):
        self.permit, self.words, self.home, self.allowed = (permit, words, home,
                                                            allowed or (lambda path, **kw: Path(path)))
        self.outputs, self.imported = outputs or Outputs(), {}  # files read in: (workbook, path, its state) -> sheet
        self.app, self.book, self.source = None, None, None
        self.worked = {}  # workbook -> the request that used it last
        self.unsure = []  # [(names in one form, why)]: groups of names that may or may not be the same
        self.steps, self.saved, self.made = [], set(), set()  # undo steps; copied workbooks; sheets of this task
        self.notes, self.flat, self.formats = [], {}, {}  # what the model must tell; reports -> the sheet with their plain list
        self._step, self.known = None, []  # the last tables, so that they need not be examined again

    # -- finding the program, the workbook and the sheet ------------------------------------------------
    def _books(self):
        """[(application, workbook)] of every open window, the frontmost first."""
        out, seen = [], set()
        for hwnd in com.windows('XLMAIN'):
            view = com.object_in(hwnd, 'EXCEL7')
            if view is None:
                continue
            try:
                app, book = view.Application, view.Parent
                key = int(app.Hwnd), str(book.Name)
                if key not in seen:
                    seen.add(key)
                    out.append((app, book))
            except Exception:
                continue
        return out

    def attach(self, name=None, create=False):
        """Use the workbook with this name, else the one of this task, else the one in front."""
        com.check()
        books = self._books()
        there = {str(b.FullName) for _, b in books}
        self.made = {m for m in self.made if m[0] in there}  # another "工作簿1" that comes later is not ours
        if name:
            key = tables.fold(Path(str(name)).stem)
            match = ([b for b in books if tables.fold(Path(str(b[1].Name)).stem) == key]
                     or [b for b in books if key in tables.fold(str(b[1].Name))])
            if not match:
                raise OfficeError(f'No open workbook is called "{name}". Open are: '
                                  + (', '.join(str(b.Name) for _, b in books) or 'none')
                                  + '. Open a file with {"op":"open","path":...}')
            found = match[0]
        else:
            found = (next((b for b in books if self.book and str(b[1].FullName) == self.book), None)
                     or (books[0] if books else None))
        if found is None:
            if not create:
                raise OfficeError('No workbook is open. Use {"op":"open","path":"..."} for a file or {"op":"new"} for an empty one')
            self.app = com.create('Excel.Application')
            self.app.Visible = True
            self.app.UserControl = True
            return None
        self.app, book = found
        if str(book.FullName) != self.book:
            self.source = None
        self.book = str(book.FullName)
        return book

    def sheet(self, book, name=None):
        names = [str(book.Worksheets(i).Name) for i in range(1, book.Worksheets.Count + 1)]
        if name in (None, ''):
            name = self.source if self.source in names else str(book.ActiveSheet.Name)
            if name not in names:
                name = names[0]
        elif isinstance(name, int) and 1 <= name <= len(names) and str(name) not in names:
            name = names[name - 1]
        key = tables.fold(str(name))
        near = [n for n in names if tables.fold(n) == key] or [n for n in names if key in tables.fold(n)]
        if len(near) != 1:
            raise OfficeError(f'No sheet is called "{name}". The sheets are: ' + ', '.join(names)[:500])
        return book.Worksheets(near[0])

    # -- reading ---------------------------------------------------------------------------------------
    @staticmethod
    def _values(area, formulas=False):
        got = area.Formula if formulas else area.Value2
        return [list(row) for row in got] if isinstance(got, tuple) and got and isinstance(got[0], tuple) else [[got]]

    def _contents(self, area):
        """What to write back to have the same cells again: formulas, numbers as numbers and texts as texts."""
        values, formulas = self._values(area), self._values(area, formulas=True)
        return [[f if isinstance(f, str) and f.startswith('=') and f != v else plain(v) for v, f in zip(*pair)]
                for pair in zip(values, formulas)]

    def grid(self, sheet, area=None):
        """(values, first row, first column) of the used part, or of an area like B3:F200."""
        try:
            cells = sheet.Range(str(area)) if area else sheet.UsedRange
        except Exception:
            raise OfficeError(f'"{area}" is no range. Write it like A1:F200') from None
        if area:
            cells = self.app.Intersect(cells, sheet.UsedRange) or cells
        size = cells.Rows.Count * cells.Columns.Count
        if size > MAX_CELLS:
            raise OfficeError(f'{size:,} cells are too many at once. Give a smaller "range"')
        return self._values(cells), int(cells.Row), int(cells.Column)

    def table(self, args, book=None):
        """(sheet, table) that a step works on: "sheet", "range" and "table" choose it, else the one used before."""
        book = book or self.attach(args.get('book'))
        area, sheet = args.get('range'), None
        listed = args.get('table')
        if listed:
            for i in range(1, book.Worksheets.Count + 1):
                for n in range(1, book.Worksheets(i).ListObjects.Count + 1):
                    if tables.fold(str(book.Worksheets(i).ListObjects(n).Name)) == tables.fold(str(listed)):
                        sheet, area = book.Worksheets(i), book.Worksheets(i).ListObjects(n).Range.Address(False, False)
            if sheet is None:
                raise OfficeError(f'No table is called "{listed}"')
        if isinstance(area, str) and '!' in area:
            name, _, area = area.rpartition('!')
            sheet = self.sheet(book, name.strip("'"))
        sheet = sheet or self.sheet(book, args.get('sheet'))
        values, row, col = self.grid(sheet, area)
        found = tables.regions(values)
        if not found:
            raise OfficeError(f'The sheet "{sheet.Name}" is empty')
        region = (0, len(values), 0, max(map(len, values))) if area else found[0]
        key = str(book.FullName), str(sheet.Name), row, col, area
        for known, old, table, self.formats in self.known:
            if known == key and old == values:  # nothing has changed since the last step
                self.source, self.others = table.where, len(found) - 1 if not area else 0
                return sheet, table
        dates, self.formats = [], {}
        middle = [r for r in range(region[0], region[1])]
        for c in range(region[2], region[3]):
            sample = next((r for r in middle[len(middle) // 2:] + middle[::-1] if is_number(values[r][c])), None)
            if sample is not None:
                look = str(sheet.Cells(row + sample, col + c).NumberFormat or '')
                self.formats[c - region[2]] = look
                if is_date_format(look):
                    dates.append(c)
        table = tables.read_table(self._day_heads(sheet, values, region, row, col), region=region, offset=(row - 1, col - 1), dates=dates,
                                  merged=self.merged(sheet, row, col, len(values), max(map(len, values))))
        if not table.rows:
            raise OfficeError(f'The table on "{sheet.Name}" has a header but no rows')
        table.where = str(sheet.Name)
        if not table.unit and region[0]:  # an empty row lies between "单位：万元" and the table
            table.unit = reports.unit_in([v for line in values[max(0, region[0] - 8):region[0]] for v in line if isinstance(v, str)])
        self.source = table.where
        self.others = len(found) - 1 if not area else 0
        self.known = [k for k in self.known if k[0] != key][-2:] + [(key, values, table, self.formats)]
        return sheet, table

    @staticmethod
    def _day_heads(sheet, values, region, row, col):
        """The values with real days in a header written the way Excel shows them. A header it is when all numbers of the row
        are days and the row below holds no days there."""
        out = values
        for r in range(region[0], min(region[0] + 8, region[1] - 1)):
            there = [c for c in range(region[2], region[3]) if is_number(values[r][c])]
            if (len(there) < 2 or len(there) > 400 or not all(36526 <= values[r][c] <= 55153 for c in there)
                    or any(is_number(values[r + 1][c]) and 36526 <= values[r + 1][c] <= 55153 for c in there)):
                continue
            cells = [sheet.Cells(row + r, col + c) for c in there]
            if all(is_date_format(cell.NumberFormat) for cell in cells):
                out = list(out)
                out[r] = list(values[r])
                for c, cell in zip(there, cells):
                    shown = str(cell.Text).strip()
                    out[r][c] = tables.Title(shown if shown.strip('#') else show(values[r][c], 'date'))
        return out

    def merged(self, sheet, row, col, high, wide):
        """The areas of merged cells in a block as (top, left, bottom, right), counted from its first cell. Most sheets have
        none, and one question tells that; else the block is halved until each area is found."""
        out, stack, until = set(), [(0, 0, high - 1, wide - 1)], time.monotonic() + 8
        while stack:
            a, b, c, d = stack.pop()
            area = sheet.Range(address(row + a, col + b, row + c, col + d))
            state = area.MergeCells
            if state is not None and not state:
                continue
            if state:
                one = area.Cells(1, 1).MergeArea
                top, left = int(one.Row) - row, int(one.Column) - col
                low, right = top + int(one.Rows.Count) - 1, left + int(one.Columns.Count) - 1
                out.add((top, left, low, right))
                if right < d:
                    stack.append((a, right + 1, c, d))
                if low < c:
                    stack.append((low + 1, b, c, min(right, d)))
            elif c - a >= d - b:
                stack += [(a, b, (a + c) // 2, d), ((a + c) // 2 + 1, b, c, d)]
            else:
                stack += [(a, b, c, (b + d) // 2), (a, (b + d) // 2 + 1, c, d)]
            com.check()
            if time.monotonic() > until:
                self.notes.append(f'"{sheet.Name}" has too many merged cells to look at all of them; names under merged cells may be missing. Give a smaller "range"')
                break
        return sorted(out)

    def list_of(self, args, book=None):
        """Like `table`, for steps that calculate: a report becomes a plain list, with its totals left out and its merged names
        filled down. What was done is told with the answer."""
        sheet, table = self.table(args, book)
        self._tell_levels(table)
        if not reports.needs_work(table):
            return sheet, table
        flat, told, wrong = reports.flatten(table)
        self._tell_report(table, told, wrong)
        if not flat.rows:
            raise OfficeError(f'"{table.where}" holds only totals')
        return sheet, flat

    def _tell_levels(self, table):
        if warning := reports.levels(table):
            self.notes.append(warning)

    def _tell_report(self, table, told, wrong):
        if told:
            self.notes.append(f'"{table.where}" is a report, worked on as a plain list: ' + '; '.join(told))
        if wrong:
            self.notes.append(f'WRONG TOTALS in the report "{table.where}", tell the user: ' + '; '.join(wrong[:6])
                              + (f' and {len(wrong) - 6} more' if len(wrong) > 6 else ''))

    def data(self, args, book=None):
        """Like `list_of`, for results that stay linked to their cells: the plain list gets a sheet of its own."""
        sheet, table = self.table(args, book)
        self._tell_levels(table)
        if not reports.needs_work(table):
            return sheet, table
        book = sheet.Parent
        key, state = (self.book, table.where, table.top, table.left), hash(repr((table.names, table.rows)))
        flat, told, wrong = reports.flatten(table)
        names = [str(book.Worksheets(i).Name) for i in range(1, book.Worksheets.Count + 1)]
        old = self.flat.get(key)
        self._tell_report(table, told, wrong)
        if not flat.rows:
            raise OfficeError(f'"{table.where}" holds only totals')
        if not (old and old[0] == state and old[1] in names):
            made = self.new_sheet(book, f'{table.where[:24]}-明细', show_it=False)
            made.Activate()
            self.write_table(made, flat.names, flat.rows, flat)
            self.origin(made, f'来源：{self.span(table).replace("$", "")}\n' + '；'.join(told))
            old = self.flat[key] = state, str(made.Name)
            self.notes.append(f'The plain list is on the new sheet "{made.Name}"; the report itself is unchanged')
        return self.table({'sheet': old[1]}, book)

    def notes_told(self):
        """What belongs to the answer of a step besides its result."""
        out, self.notes = list(dict.fromkeys(self.notes)), []
        return ''.join(f'\nNOTE: {n}' for n in out)[:1500]

    @staticmethod
    def origin(sheet, text):
        """Where the figures of a sheet come from, as a note on its first cell, where it disturbs no calculation."""
        try:
            note = sheet.Range('A1').AddComment(str(text)[:900])
            note.Shape.TextFrame.AutoSize = True
        except Exception:
            pass  # the answer names the source as well

    def _remember(self, book, sheet, table, rows):
        """A table just written needs no second analysis: it holds as long as the sheet shows the same values."""
        columns = [replace(c, odd=0) if c.kind == 'date' else c for c in table.columns]
        for c, name in zip(columns, table.names):
            c.name = name
        rows = [[None if v == '' else v for v in r] for r in rows]
        written = tables.Table(table.names, rows, 1, 0, 1, 0, columns, str(sheet.Name))
        looks = {i: str(sheet.Cells(2, i + 1).NumberFormat or '')
                 for i, c in enumerate(columns) if c.kind in ('number', 'date')}
        self.known = self.known[-2:] + [((str(book.FullName), str(sheet.Name), 1, 1, None), [list(table.names)] + rows,
                                         written, looks)]

    @staticmethod
    def span(table, name=None, sheet=True):
        """The absolute address of the data of one column, or of the whole table with its header."""
        first, last = table.top + 1, table.top + len(table.rows)
        if name is None:
            return ((quoted(table.where) if sheet else '')
                    + address(first - max(1, table.head) if table.head else first, table.left + 1, last,
                              table.left + len(table.names), True))
        col = table.left + 1 + table.index(name)
        return (quoted(table.where) if sheet else '') + address(first, col, last, col, True)

    def look_of(self, table, name):
        """The number format of a column of the source, or one that suits its values."""
        look = getattr(self, 'formats', {}).get(table.index(name), '') if name != '*' else ''
        if look and look != 'General':
            return look
        numbers = [v for v in tables.numbers_of(table, name) if v is not None] if name != '*' else [1]
        return '#,##0' if all(float(v).is_integer() for v in numbers) else '#,##0.00'

    # -- writing ---------------------------------------------------------------------------------------
    def put(self, sheet, row, col, rows, live=False):
        """Write rows of values. `live` rows may hold formulas; everything else stays what it is."""
        com.check()
        wide = max(map(len, rows))
        rows = [[(v if live else plain(v)) for v in r] + [None] * (wide - len(r)) for r in rows]
        area = sheet.Range(address(row, col, row + len(rows) - 1, col + wide - 1))
        try:
            if live and any(isinstance(v, str) and MODERN.search(v) for r in rows for v in r):
                area.Value2 = com.grid([[None if isinstance(v, str) and v.startswith('=') else v for v in r]
                                        for r in rows])
                for r, line in enumerate(rows):
                    for c, v in enumerate(line):
                        if isinstance(v, str) and v.startswith('='):
                            sheet.Cells(row + r, col + c).Formula2 = v
            else:
                area.Formula = com.grid(rows)
        except Exception as error:
            wrong = next((v for r in rows for v in r if isinstance(v, str) and v.startswith('=')), '')
            raise OfficeError(com.explain(error)
                              + (f'. Check the formulas, the first is {wrong[:120]}' if wrong else '')) from None
        return area

    def new_sheet(self, book, name, show_it=True):
        """Add a sheet at the end and remember it for undo."""
        name = re.sub(r"[\[\]:*?/\\]", ' ', str(name)).strip().strip("'")[:28] or '结果'
        names = {str(book.Sheets(i).Name).lower() for i in range(1, book.Sheets.Count + 1)}
        final, n = name, 2
        while final.lower() in names:
            final, n = f'{name}{n}', n + 1
        sheet = book.Worksheets.Add(None, book.Sheets(book.Sheets.Count))
        sheet.Name = final
        sheet.Cells.Font.Name = FONT
        sheet.Cells.Font.Size = 10
        self.made.add((self.book, final))
        self._undo(f'the sheet "{final}"', lambda book: self._drop_sheet(book, final))
        if show_it:
            sheet.Activate()
            self.app.ActiveWindow.DisplayGridlines = False
        return sheet

    def _drop_sheet(self, book, name):
        self.made.discard((self.book, name))
        book.Worksheets(name).Delete()

    def _undo(self, what, action):
        if self._step is not None:
            self._step.append((what, action))

    def _before(self, sheet, area=None):
        """Called before cells that already existed are changed: a copy of the file once, and the old content for undo."""
        book, key = sheet.Parent, (self.book, str(sheet.Name))
        if key not in self.made and self.book not in self.saved:
            self.saved.add(self.book)
            self._copy(book)
        if area is None:
            return
        size = area.Rows.Count * area.Columns.Count
        if size <= 400_000:
            old, where, name = self._contents(area), area.Address(False, False), key[1]

            def back(book):
                book.Worksheets(name).Range(where).Formula = com.grid(old)
            self._undo(f'{where} on "{sheet.Name}"', back)

    def _copy(self, book):
        """Keep the last ten copies of workbooks as they were before Skydive changed them."""
        if not self.home or not str(book.Path) or '://' in str(book.Path):
            return
        try:
            folder = Path(self.home) / 'backups'
            folder.mkdir(parents=True, exist_ok=True)
            name = Path(str(book.Name))
            book.SaveCopyAs(str(folder / f'{name.stem[:60]}-{datetime.now():%Y%m%d-%H%M%S}{name.suffix}'))
            for old in sorted((p for p in folder.iterdir() if p.is_file() and re.search(r'-\d{8}-\d{6}\.\w+$', p.name)),
                              key=lambda p: p.stat().st_mtime)[:-10]:
                old.unlink()
        except Exception:
            pass  # undo still works; a full disk must not stop the task

    def _own(self, sheet):
        return (self.book, str(sheet.Name)) in self.made

    def dress(self, sheet, row, col, rows, cols, looks=(), total=False, title=None):
        """Header, thin lines, number formats and widths of a finished table."""
        whole = sheet.Range(address(row, col, row + rows - 1, col + cols - 1))
        head = sheet.Range(address(row, col, row, col + cols - 1))
        head.Font.Bold, head.Interior.Color, head.WrapText, head.VerticalAlignment = True, rgb(HEAD), True, -4108
        if rows > 1:
            line = whole.Borders(12)
            line.LineStyle, line.Color = 1, rgb(RULE)
        edge = whole.Borders(9)
        edge.LineStyle, edge.Color = 1, rgb('#b8c0cc')
        for i, look in enumerate(looks):
            if look and rows > 1:
                sheet.Range(address(row + 1, col + i, row + rows - 1, col + i)).NumberFormat = look
                sheet.Cells(row, col + i).HorizontalAlignment = -4152
        if total:
            last = sheet.Range(address(row + rows - 1, col, row + rows - 1, col + cols - 1))
            last.Font.Bold = True
        if title:
            cell = sheet.Cells(row - 1, col)
            cell.Value2, cell.Font.Bold, cell.Font.Size = plain(title), True, 12
        few = 1500
        # all of a long table takes seconds
        (whole if rows <= few else sheet.Range(address(row, col, row + few - 1, col + cols - 1))).Columns.AutoFit()
        for i in range(cols):
            width = sheet.Columns(col + i).ColumnWidth
            # a number that does not fit is shown as ####: the largest and the smallest decide
            if rows > few and i < len(looks) and looks[i]:
                area, sums = (sheet.Range(address(row + few, col + i, row + rows - 1, col + i)),
                              self.app.WorksheetFunction)
                if sums.Count(area):
                    for value in (sums.Max(area), sums.Min(area)):
                        area.Cells(int(sums.Match(value, area, 0)), 1).Columns.AutoFit()
                        width = max(width, sheet.Columns(col + i).ColumnWidth)
            sheet.Columns(col + i).ColumnWidth = min(42, max(9, (width or 9) + 1.5))

    def freeze(self, sheet, row, col=0):
        sheet.Activate()
        view = self.app.ActiveWindow
        view.FreezePanes = False
        view.ScrollRow = view.ScrollColumn = 1
        view.SplitRow, view.SplitColumn = row, col
        view.FreezePanes = True

    def write_table(self, sheet, names, rows, table=None, looks=None):
        """A result table at A1 with everything that makes it handy: formats, a frozen header and filter buttons."""
        if looks is None:
            looks = []
            for name in names:
                try:
                    column = table.column(name) if table else None
                except DataError:
                    column = None
                looks.append('' if column is None or column.kind not in ('number', 'date') else
                             (getattr(self, 'formats', {}).get(table.index(name)) or '')
                             if column.kind == 'number' and column.role == 'id' else
                             (self.look_of(table, name) if column.kind == 'number'
                              else (lambda f: f if is_date_format(f)
                                    else 'yyyy-mm-dd')(getattr(self, 'formats', {}).get(table.index(name), ''))))
        for start in range(0, len(rows), 20000):
            self.put(sheet, 2 + start, 1, rows[start:start + 20000])
        self.put(sheet, 1, 1, [names])
        self.dress(sheet, 1, 1, len(rows) + 1, len(names), looks)
        self.freeze(sheet, 1)
        if rows:
            sheet.Range(address(1, 1, len(rows) + 1, len(names))).AutoFilter()

    # -- steps: workbooks ------------------------------------------------------------------------------
    def do(self, args):
        """Carry out one step and return what the model has to know about it."""
        name, step = com.step_of(self, args, ALIASES)
        if name != 'undo':
            self._step = []
        app, settings = None, {}
        try:
            if name not in ('new', 'open', 'import', 'combine', 'invoices', 'undo'):
                self.attach(args.get('book'))
                app = self.app
                if app.Interactive and not app.Ready:
                    raise OfficeError('Excel is busy: a cell is being edited or a dialog is open. Finish that first, for example with `press enter into "window title"`')
                settings = {k: getattr(app, k) for k in ('ScreenUpdating', 'EnableEvents', 'DisplayAlerts')}
                # no macro of the workbook runs meanwhile
                app.ScreenUpdating = app.EnableEvents = app.DisplayAlerts = False
            self.notes = []
            told = step(args)
            return told + self.notes_told()
        except (OfficeError, com.Declined):
            raise
        except DataError as error:
            raise OfficeError(str(error)) from None
        except Exception as error:
            if type(error).__name__ == 'COMError':
                raise OfficeError(com.explain(error)) from error
            raise
        finally:
            for key, value in settings.items():
                try:
                    setattr(app, key, value)
                except Exception:
                    pass
            if self.book:
                self.worked[self.book] = self.words()
            if name != 'undo' and self._step:
                self.steps.append((self.book, self._step))
                del self.steps[:-20]
            self._step, self.app = None, None  # a program that is held here could not end when the user closes it

    def op_new(self, args):
        book = self.attach(None) if self._books() else self.attach(create=True)
        book = self.app.Workbooks.Add()
        self.book, self.source = str(book.FullName), None
        name = args.get('sheet')
        if name:
            book.Worksheets(1).Name = str(name)[:31]
        self.made |= {(self.book, str(book.Worksheets(i).Name)) for i in range(1, book.Worksheets.Count + 1)}
        return f'New workbook "{book.Name}" with the sheet "{book.Worksheets(1).Name}" is open'

    def op_open(self, args):
        path = self.allowed(args.get('path') or args.get('file') or args.get('text') or '', reading=True)
        if path.suffix.lower() in ('.csv', '.tsv', '.txt', '.pdf') or path.suffix.lower() in scanning.PICTURES:
            return self.op_import(args)
        if path.suffix.lower() not in ('.xlsx', '.xlsm', '.xls', '.xlsb', '.ods'):
            raise OfficeError(f'{path.name} is no spreadsheet')
        for app, book in self._books():
            if str(book.FullName).lower() == str(path).lower():
                book.Activate()
                self.app, self.book, self.source = app, str(book.FullName), None
                return f'"{book.Name}" was already open.\n' + self.op_look({})
        self._ready_app()
        self._open(path)
        return self.op_look({})

    def _ready_app(self):
        if self._books():
            self.attach(None)
        else:
            self.attach(create=True)

    def _open(self, path, reading=False):
        """Open without running macros and without fetching linked files."""
        app, before = self.app, self.app.AutomationSecurity
        alerts = app.DisplayAlerts
        try:
            app.AutomationSecurity, app.DisplayAlerts = 3, False
            book = app.Workbooks.Open(str(path), 0, reading)
        finally:
            app.AutomationSecurity, app.DisplayAlerts = before, alerts
        if not reading:
            self.book, self.source = str(book.FullName), None
        return book

    def op_import(self, args):
        """A CSV or text file as a sheet, with codes like 00123 kept and the encoding found out."""
        stamp = None
        if args.get('text') and not (args.get('path') or args.get('file')):
            path, rows = (Path(re.sub(r'[\\/:*?"<>|.]', ' ', str(args.get('name') or args.get('sheet') or '数据'))),
                          tables.parse_text(str(args['text'])))
        else:
            path = self.allowed(args.get('path') or args.get('file') or '', reading=True)
            if path.suffix.lower() == '.pdf' or path.suffix.lower() in scanning.PICTURES:
                return self._picture_table(path, args)
            stamp = str(path).lower(), Outputs._stamp(path)
            known = self.imported.get(stamp)
            if known and not (args.get('new') or args.get('sheet') or args.get('name') or args.get('again')):
                there = next(((app, book) for app, book in self._books() if str(book.FullName) == known[0]), None)
                if there and any(str(there[1].Worksheets(i).Name) == known[1]
                                 for i in range(1, there[1].Worksheets.Count + 1)):
                    self.app, self.book, self.source = there[0], known[0], known[1]
                    return (f'{path.name} is already in the sheet "{known[1]}", nothing was read again.\n'
                            + self.op_look({'sheet': known[1]}))
            rows = tables.parse_text(tables.decode(path.read_bytes()))
        if not rows:
            raise OfficeError(f'{path.name} is empty')
        wants_new = (not args.get('book') and _NEW_BOOK.search(self.words())
                     and self.worked.get(self.book) != self.words())
        if self._books() and not args.get('new') and not wants_new:
            book = self.attach(args.get('book'))
        else:
            self.op_new({})
            book = self.attach(None)
        first = book.Worksheets(1)
        fresh = self._own(first) and book.Worksheets.Count == 1 and self.app.WorksheetFunction.CountA(first.Cells) == 0
        sheet = first if fresh else self.new_sheet(book, path.stem)
        if fresh:
            sheet.Name = re.sub(r"[\[\]:*?/\\']", ' ', path.stem).strip()[:31] or 'Sheet1'
            self.made.add((self.book, str(sheet.Name)))
        table = tables.read_table(rows) if len(rows) > 1 else None
        if table and table.head == 1 and table.top == 1:
            self.formats = {}
            body = [[tables.to_date(v) if c.kind == 'date' and isinstance(v, str) and tables.to_date(v) is not None
                     else v for v, c in zip(row, table.columns)] for row in rows[1:]]
            self.write_table(sheet, table.names, body, table)
            self._remember(book, sheet, table, body)
        else:
            self.put(sheet, 1, 1, rows)
        self.source = str(sheet.Name)
        if stamp:
            self.imported[stamp] = str(book.FullName), str(sheet.Name)
        return (f'Read {len(rows):,} lines of {path.name} into the sheet "{sheet.Name}".\n'
                + self.op_look({'sheet': str(sheet.Name)}))

    def op_save(self, args):
        from guard import _HOLD_BACK
        book, asked = self.attach(args.get('book')), self.words()
        path = args.get('path') or args.get('as') or args.get('file')
        if path:
            path = self.allowed(path, writing=True)
            if path.suffix.lower() not in ('.xlsx', '.xlsm', '.xlsb', '.csv'):
                path = path.with_name(path.name + '.xlsx')
        if str(book.Path) and (not path or str(path).lower() == str(book.FullName).lower()):
            if (str(book.FullName).lower() not in self.outputs.ours
                    and (not re.search(r'保存|存(?:一下|好|起来|回|到)|save|保管', asked, re.I) or _HOLD_BACK.search(asked))):
                self.permit('model', f'保存并覆盖原文件 {book.Name}')
            book.Save()
            return f'Saved {book.FullName}'
        path = self.outputs.goal(path or self.allowed(f'{Path(str(book.Name)).stem}.xlsx', writing=True))
        before = self.app.DisplayAlerts
        self.app.DisplayAlerts = False
        old = self.book
        self.outputs.ours.add(str(path).lower())
        try:
            book.SaveAs(str(path), {'.xlsx': 51, '.xlsm': 52, '.xlsb': 50, '.csv': 62}[path.suffix.lower()])
        finally:
            self.app.DisplayAlerts = before
        self.book = str(book.FullName)
        self.outputs.known.add(path)
        self.imported = {k: (self.book if v[0] == old else v[0], v[1]) for k, v in self.imported.items()}
        self.made |= {(self.book, name) for own, name in self.made if own == old}
        # undo finds the book by its new name
        kept = [(self.book if own == old else own, actions) for own, actions in self.steps]
        self.steps.clear()
        self.steps.extend(kept)
        return f'Saved as {path}'

    def op_export(self, args):
        if re.search(r'(?:^|\.)xls[xm]$', str(args.get('path') or args.get('as') or '').strip(), re.I):
            return self.op_save(args)
        return self._export(args)

    def _export(self, args):
        """PDF of a sheet or the workbook, CSV of a sheet, or PNG pictures of the charts."""
        book = self.attach(args.get('book'))
        path = self.allowed(args.get('path')
                            or f'{Path(str(book.Name)).stem}.{str(args.get("as") or "pdf").strip(".")}', writing=True)
        kind = path.suffix.lower()
        if kind == '.pdf':
            path = self.outputs.goal(path)
            what = self.sheet(book, args['sheet']) if args.get('sheet') else book
            for i in range(1, book.Worksheets.Count + 1):
                if not args.get('sheet') or str(book.Worksheets(i).Name) == str(what.Name):
                    page = book.Worksheets(i).PageSetup
                    page.Zoom, page.FitToPagesWide, page.FitToPagesTall = False, 1, False
            what.ExportAsFixedFormat(0, str(path))
            self.outputs.note(path)
            return f'Exported {path}'
        if kind in ('.csv', '.txt', '.tsv'):
            import csv
            path, (values, _, _) = (self.outputs.goal(path),
                                    self.grid(self.sheet(book, args.get('sheet')), args.get('range')))
            sheet, dates = self.sheet(book, args.get('sheet')), set()
            for c in range(len(values[0])):
                sample = next((r for r in range(len(values) - 1, -1, -1) if is_number(values[r][c])), None)
                if sample is not None and is_date_format(sheet.UsedRange.Cells(sample + 1, c + 1).NumberFormat):
                    dates.add(c)
            with open(path, 'w', encoding='utf-8-sig', newline='') as out:
                csv.writer(out, delimiter='\t' if kind == '.tsv' else ',').writerows(
                    [show(v, 'date') if c in dates and is_number(v) else tables.ERRORS.get(v, v) if tables.is_error(v)
                     else tables.clean_float(v) for c, v in enumerate(row)] for row in values)
            self.outputs.note(path)
            return f'Exported {len(values):,} lines to {path}'
        if kind == '.png':
            out = [str(p) for p in self.pictures(book, args.get('chart'), self.outputs.goal(path))]
            for made in out:
                self.outputs.note(made)
            return f'Exported {len(out)} chart pictures: ' + ', '.join(out)
        raise OfficeError('Export as .pdf, .csv or .png')

    def pictures(self, book, name=None, path=None, folder=None):
        """PNG files of one chart or of all of them."""
        out, before = [], str(book.ActiveSheet.Name)
        for sheet, chart in self._charts(book, name):
            target = free_name(path if path and (name or not out)
                               else (path.with_name(f'{path.stem}-{len(out) + 1}.png') if path
                                     else Path(folder) / f'{chart.Name}.png'))
            sheet.Activate()
            was, self.app.ScreenUpdating = self.app.ScreenUpdating, True  # Excel draws nothing into the file otherwise
            chart.Activate()
            chart.Chart.Export(str(target), 'PNG')
            self.app.ScreenUpdating = was
            if not target.exists() or target.stat().st_size < 1000:
                raise OfficeError(f'Excel gave an empty picture for {chart.Name}')
            out.append(target)
        book.Worksheets(before).Activate()
        if not out:
            raise OfficeError(f'There is no chart{f" called {name}" if name else ""}')
        return out

    def _charts(self, book, name=None):
        out = []
        for i in range(1, book.Worksheets.Count + 1):
            sheet = book.Worksheets(i)
            for n in range(1, sheet.ChartObjects().Count + 1):
                chart = sheet.ChartObjects(n)
                title = str(chart.Chart.ChartTitle.Text) if chart.Chart.HasTitle else ''
                if not name or tables.fold(str(name)) in (tables.fold(str(chart.Name)), tables.fold(title)):
                    out.append((sheet, chart))
        return out

    # -- steps: looking --------------------------------------------------------------------------------
    def op_look(self, args):
        """The workbook at a glance and the table on one sheet: columns, ranges, first rows and problems."""
        book = self.attach(args.get('book'))
        lines = [f'Workbook "{book.Name}"' + (f' in {book.Path}' if str(book.Path) else ' (never saved)')]
        parts = []
        for i in range(1, min(book.Worksheets.Count, 30) + 1):
            sheet = book.Worksheets(i)
            used = sheet.UsedRange
            empty = used.Rows.Count * used.Columns.Count == 1 and used.Value2 is None
            charts = sheet.ChartObjects().Count
            parts.append(f'"{sheet.Name}" ' + ('empty' if empty else used.Address(False, False))
                         + (f' +{charts} charts' if charts else '') + ('' if sheet.Visible == -1 else ' hidden'))
        lines.append('Sheets: ' + '; '.join(parts))
        try:
            sheet, table = self.table(args, book)
        except (OfficeError, DataError) as error:
            return '\n'.join(lines + [str(error)])
        lines.append(self.describe(table))
        if self.others:
            lines.append(f'There are {self.others} more separate blocks on this sheet; choose one with "range"')
        return '\n'.join(lines)[:4200]

    def describe(self, table):
        total = len(table.rows)
        out = [f'Table on "{table.where}": {self.span(table, sheet=False).replace("$", "")}, {total:,} rows'
               + ('' if table.head else ', no header, so the columns got names')
               + (f', {table.totals} total rows below are left out' if table.totals else '')]
        needs, wrong = reports.needs_work(table), []
        if needs or table.below:
            flat, _, wrong = reports.flatten(table)
        if needs:
            inside, joined = len(reports.totals_inside(table)) + table.totals, sum(m[2] > m[0] for m in set(table.merged.values()))
            out.append('This is a report: ' + ', '.join(filter(None, [
                f'{table.head} header rows, joined to names like "{next((n for n in table.names if "-" in str(n)), table.names[-1])}"' if table.head > 1 else '',
                f'{inside} total rows' if inside else '', f'{joined} merged names' if joined else '']))
                       + '. Steps that calculate (summary, chart, filter, query, ...) leave the totals out and fill the names down by themselves; the figures below are without the totals')
            table = flat
        if table.unit:
            out.append(f'The figures are in {table.unit}')
        if warning := reports.levels(table):
            out.append(warning)
        if wrong:
            out.append('WRONG TOTALS in this table, tell the user: ' + '; '.join(wrong[:6]))
        for column in table.columns[:40]:
            values = table.values(column.name)
            text = f'- {column.name}: {"empty" if column.kind == "empty" else column.role if column.kind == "number" and column.role != "group" else column.kind}'
            if column.kind == 'date':
                days = [d for d in (tables.comparable(v, 'date') for v in values if not blank(v)) if d is not None]
                text += f', {show(min(days), "date")} to {show(max(days), "date")}' if days else ''
            elif column.kind == 'number' and column.role != 'id':
                numbers = [v for v in map(tables.to_number, values) if v is not None]
                text += f', min {show(min(numbers))}, max {show(max(numbers))}, average {show(sum(numbers) / len(numbers))}' + (f', sum {show(math.fsum(numbers))}' if column.role == 'measure' else '')
            elif column.kind != 'empty':
                count = {}
                for v in values:
                    if not blank(v):
                        count[show(v)] = count.get(show(v), 0) + 1
                top = sorted(count.items(), key=lambda p: -p[1])[:6]
                text += (f', {column.distinct} different'
                         + (': ' + ', '.join(f'{k[:24]}×{n}' if column.role == 'group' else k[:24] for k, n in top)
                            if column.role != 'id' else f', like {top[0][0][:24]}'))
            out.append(text)
        if len(table.columns) > 40:
            out.append('More columns: ' + ', '.join(table.names[40:])[:400])
        out.append('First rows: ' + ' / '.join(' | '.join(_cut(show(v, c.kind), 20)[:90]
                                                          for v, c in zip(row, table.columns))
                                                          for row in table.rows[:2])[:500])
        found = tables.issues(table)
        out.append('Problems in the data: '
                   + ('; '.join(f'{kind}{f" in {name}" if name else ""}: {n}' for kind, name, n, _ in found)[:600]
                      if found else 'none found'))
        return '\n'.join(out)

    def op_read(self, args):
        """Cells as text. With "where" or "columns" only what fits."""
        if args.get('where') or args.get('columns') or args.get('rows'):
            _, table = self.list_of(args)
            picked = tables.select(table, args.get('where'), any_of(args))
            cols = [table.index(n) for n in tables._as_list(args.get('columns'))] or range(len(table.names))
            start = max(0, int(tables.to_number(args.get('from') or 1) or 1) - 1)
            most = min(ROWS_BACK, int(tables.to_number(args.get('rows')) or ROWS_BACK),
                       CELLS_BACK // max(1, len(cols)) or 1)
            lines = ['row | ' + ' | '.join(table.names[c] for c in cols)]
            lines += [f'{table.places[r] if table.places else table.top + 1 + r} | '
                      + ' | '.join(_cut(show(table.rows[r][c], table.columns[c].kind), 60) for c in cols)
                      for r in picked[start:start + most]]
            more = len(picked) - start - most
            return '\n'.join(lines) + (f'\n{more:,} more; go on with "from":{start + most + 1}' if more > 0
                                       else f'\n{len(picked):,} rows in all')
        sheet = self.sheet(self.attach(args.get('book')), args.get('sheet'))
        values, row, col = self.grid(sheet, args.get('range'))
        lines, count = [], 0
        for r, line in enumerate(values):
            if count + len(line) > CELLS_BACK or len(lines) >= ROWS_BACK:
                lines.append(f'... {len(values) - r:,} more rows; read them with "range":"{address(row + r, col, row + len(values) - 1, col + len(line) - 1)}"')
                break
            count += len(line)
            texts = [tables.ERRORS.get(v, show(v)) if tables.is_error(v) else show(v) for v in line]
            for c, v in enumerate(line):
                if (is_number(v) and 20000 < v < 80000 and count <= CELLS_BACK
                        and is_date_format(sheet.Cells(row + r, col + c).NumberFormat)):
                    texts[c] = show(v, 'date')
            lines.append(f'{row + r} | ' + ' | '.join(_cut(t, 80) for t in texts))
        head = 'row | ' + ' | '.join(letters(col + i) for i in range(len(values[0])))
        return f'"{sheet.Name}"\n{head}\n' + '\n'.join(lines)

    def op_find(self, args):
        book, needle = self.attach(args.get('book')), tables.fold(str(args.get('text') or args.get('find') or ''))
        if not needle:
            raise OfficeError('Say what to find: "text":"..."')
        out, total = [], 0
        for sheet in [self.sheet(book, args['sheet'])] if args.get('sheet') else [book.Worksheets(i)
                for i in range(1, book.Worksheets.Count + 1)]:
            values, row, col = self.grid(sheet)
            for r, line in enumerate(values):
                for c, v in enumerate(line):
                    if not blank(v) and needle in tables.fold(show(v).replace(',', '') if is_number(v) else str(v)):
                        total += 1
                        if len(out) < 20:
                            out.append(f'{sheet.Name}!{address(row + r, col + c)}: '
                                       + ' | '.join(show(x)[:24] for x in line[max(0, c - 2):c + 4]))
        return (f'{total} cells contain "{args.get("text") or args.get("find")}"'
                + ('\n' + '\n'.join(out) if out else ''))

    def op_calc(self, args):
        book = self.attach(args.get('book'))
        sheet = self.sheet(book, args.get('sheet'))
        text = formula(args.get('formula') or args.get('text') or '')
        if '[' in text:  # columns by their names, like in "column"
            _, table = self.table({k: v for k, v in args.items() if k in ('book', 'sheet')})
            for at, name in [(None, None), *self.imported.values()]:
                names = [f.strip().lstrip('@').removesuffix(':all') for f in re.findall(r'\[([^\[\]]+)\]', text)]
                if at == str(book.FullName):
                    _, table = self.table({'sheet': name})
                if all(tables.fold(n) in map(tables.fold, table.names) for n in names):
                    break
            text = re.sub(r'\[([^\[\]]+)\]', lambda f: self.span(table, f[1].strip().lstrip('@').removesuffix(':all')),
                          text)
        got = sheet.Evaluate(text)
        if isinstance(got, tuple):
            rows = [r if isinstance(r, tuple) else (r,) for r in got]
            return f'{text} gives ' + ' / '.join(' | '.join(show(v) for v in r) for r in rows[:20])
        if not isinstance(got, (int, float, str, bool, type(None))):
            got = getattr(got, 'Value2', got)  # a cell
            if hasattr(got, 'vt'):  # an error comes in a wrapping of its own
                code = re.search(r'-\d+', repr(got))
                got = int(code[0]) if code else got
        return f'{text} = ' + (tables.ERRORS[got] if tables.is_error(got) else show(got, digits=None)
                               if not is_number(got) else f'{got:,.10g}')

    @staticmethod
    def _misnamed(table):
        return [f'the column "{name}" holds {value}, so the names of the columns are in the wrong order; what they hold: '
                + ' | '.join(_cut(show(v, c.kind), 30)[:60] for v, c in zip(table.rows[0], table.columns))
                for name, value in tables.misnamed(table)[:1]]

    def _short_sums(self, sheet):
        values, row, col = self.grid(sheet)
        if len(values) * max(map(len, values), default=0) > 150_000:
            return []
        area = sheet.Range(address(row, col, row + len(values) - 1, col + max(map(len, values)) - 1))
        return tables.short_sums(self._values(area, formulas=True), self._values(area), row, col)

    def op_check(self, args):
        """Look for formula errors, charts without data and cells too narrow to show their number."""
        book, out, seen = self.attach(args.get('book')), [], 0
        self.app.Calculate()
        for sheet in [self.sheet(book, args['sheet'])] if args.get('sheet') else [book.Worksheets(i)
                for i in range(1, book.Worksheets.Count + 1)]:
            values, row, col = self.grid(sheet)
            wrong = [(address(row + r, col + c), tables.ERRORS.get(v, v)) for r, line in enumerate(values)
                     for c, v in enumerate(line) if tables.is_error(v)]
            seen += sum(not blank(v) for line in values for v in line)
            if wrong:
                out.append(f'"{sheet.Name}" has {len(wrong)} errors: ' + ', '.join(f'{a} {e}' for a, e in wrong[:8]))
            out += [f'On "{sheet.Name}" the total {text}' for text in self._short_sums(sheet)[:4]]
            for _, chart in [(None, sheet.ChartObjects(n)) for n in range(1, sheet.ChartObjects().Count + 1)]:
                series = chart.Chart.SeriesCollection()
                counts = [len(series.Item(i).Values) for i in range(1, series.Count + 1)]
                if not counts or not all(counts):
                    out.append(f'The chart "{chart.Name}" on "{sheet.Name}" shows no data')
        return (f'Checked {seen:,} filled cells and {len(self._charts(book))} charts. '
                + ('; '.join(out) if out else 'No formula errors and no empty charts'))

    # -- steps: changing cells -------------------------------------------------------------------------
    def op_write(self, args):
        """Values and formulas from a cell on, or single cells. Filled cells are kept unless "overwrite" is true."""
        book = self.attach(args.get('book'), create=False)
        rows, cells = args.get('rows') or args.get('values') or args.get('data'), args.get('cells')
        if isinstance(rows, dict):
            cells, rows = rows, None
        if isinstance(rows, list) and rows and all(isinstance(r, dict) for r in rows):
            names = list(dict.fromkeys(k for r in rows for k in r))
            rows = [names] + [[r.get(k) for k in names] for r in rows]
        if rows is None and cells is None and 'value' in args:
            rows = [[args['value']]]
        if isinstance(rows, list) and rows and not any(isinstance(r, (list, tuple)) for r in rows):
            rows = [rows]
        if args.get('header') and isinstance(args['header'], list):
            same = (rows and isinstance(rows[0], (list, tuple))
                    and [tables.fold(str(v)) for v in rows[0]] == [tables.fold(str(v)) for v in args['header']])
            rows = rows if same else [args['header']] + (rows or [])
        fresh = args.get('new_sheet')
        sheet = (self.new_sheet(book, fresh if isinstance(fresh, str) else '新表') if fresh
                 else self.sheet(book, args.get('sheet')))
        parts = []
        if isinstance(cells, dict):
            for where, value in cells.items():
                try:
                    spot = sheet.Range(str(where))
                except Exception:
                    raise OfficeError(f'"{where}" is no cell') from None
                parts.append((int(spot.Row), int(spot.Column), [[typed(value)]]))
        if rows:
            spot = sheet.Range(str(args.get('at') or args.get('cell') or args.get('range') or 'A1'))
            wide = max(len(r) if isinstance(r, (list, tuple)) else 1 for r in rows)
            rows = [[typed(v) for v in (r if isinstance(r, (list, tuple)) else [r])] for r in rows]
            parts.append((int(spot.Row), int(spot.Column), [r + [None] * (wide - len(r)) for r in rows]))
        if not parts:
            raise OfficeError('Nothing to write: give "rows":[[...],[...]] with "at":"A1", or "cells":{"B2":5}')
        done, errors, totals, short = [], [], [], []
        self.source = str(sheet.Name)
        for row, col, block in parts:
            days = {}
            for c in range(len(block[0])):
                for r, line in enumerate(block):
                    if isinstance(line[c], str) and re.fullmatch(r"'\d{4}(?:[-/.]\d{1,2}[-/.]\d{1,2}|年\d{1,2}月\d{1,2}日)", line[c].strip()) and (day := tables.to_date(line[c][1:].strip())) is not None:
                        line[c] = day  # a day the program can calculate with, not a text
                        runs = days.setdefault(c, [])
                        if runs and runs[-1][1] == r - 1:
                            runs[-1][1] = r
                        else:
                            runs.append([r, r])
            area = sheet.Range(address(row, col, row + len(block) - 1, col + len(block[0]) - 1))
            if not self._own(sheet) or not fresh:
                old = [show(v) for line in self._values(area) for v in line if not blank(v)]
                if old and not truthy(args.get('overwrite')):
                    raise OfficeError(f'Not written: {area.Address(False, False)} on "{sheet.Name}" already holds {len(old)} values ({", ".join(old[:5])}). '
                                      'Choose free cells, a "new_sheet", or add "overwrite":true if the user wants these replaced')
                self._before(sheet, area)
            self.put(sheet, row, col, block, live=True)
            for c, runs in days.items():
                for a, b in runs:
                    sheet.Range(address(row + a, col + c, row + b, col + c)).NumberFormat = 'yyyy-mm-dd'
            done.append(area.Address(False, False))
        self.app.Calculate()
        for row, col, block in parts:
            values = self._values(sheet.Range(address(row, col, row + len(block) - 1, col + len(block[0]) - 1)))
            errors += [f'{address(row + r, col + c)} {tables.ERRORS.get(v, v)}' for r, line in enumerate(values)
                       for c, v in enumerate(line) if tables.is_error(v)]
            totals += [f'{address(row + r, col + c)} = {show(values[r][c])}' for r, line in enumerate(block)
                       for c, v in enumerate(line)
                       if isinstance(v, str) and v.startswith('=') and is_number(values[r][c])]
            header = args.get('header')
            if (len(block) > 1 and header is not False
                    and all(isinstance(v, str) and not v.startswith('=') for v in block[0]) and (fresh or header)):
                looks = []
                for c in range(len(block[0])):
                    column = [line[c] for line in values[1:] if is_number(line[c])]
                    looks.append('yyyy-mm-dd' if c in days and [1, len(block) - 1] == days[c][0] else ''
                                 if not column or not all(blank(line[c]) or is_number(line[c]) for line in values[1:])
                                 else
                                 '0' if all(1900 <= v <= 2100 and float(v).is_integer() for v in column)
                                 or _CODE.search(str(block[0][c])) and all(float(v).is_integer() for v in column)
                                 else '#,##0' if all(float(v).is_integer() for v in column) else
                                 '0.0%' if all(abs(v) <= 1 for v in column) and tables._RATE.search(str(block[0][c]))
                                 else '#,##0.00')
                self.dress(sheet, row, col, len(block), len(block[0]), looks)
        if any(len(block) == 1 and len(block[0]) > 1 and all(isinstance(v, str) for v in block[0])
               for _, _, block in parts):
            try:
                short += self._misnamed(self.table({'sheet': str(sheet.Name)}, book)[1])
            except (OfficeError, DataError):
                pass  # a header without rows yet
        for row, col, block in parts:
            if any(isinstance(v, str) and v.startswith('=') for line in block for v in line):
                short += self._short_sums(sheet)
                break
        return (f'Wrote {", ".join(done)[:200]} on "{sheet.Name}"'
                + (f'. Results: {", ".join(totals[:8])}' + (' …' if len(totals) > 8 else '') if totals else '') + (
            f'. Correct this now: {"; ".join(short[:4])}' if short else '')
            + (f'. Formula errors: {", ".join(errors[:8])}. Correct them' if errors else ''))

    def op_column(self, args):
        """A calculated column: "formula":"=[利润]/[销售额]" with the names of columns in square brackets."""
        sheet, table = self.table(args)
        name = str(args.get('name') or args.get('column') or '').strip()
        text = formula(args.get('formula') or '')
        if not name or len(text) < 2:
            raise OfficeError('Give "name" and "formula", like {"op":"column","name":"利润率","formula":"=[利润]/[销售额]"}')
        first, last = table.top + 1, table.top + len(table.rows)

        def cell(found):
            word = found[1].strip().lstrip('@')
            whole = word.endswith(':all')
            col = table.left + 1 + table.index(word.removesuffix(':all'))
            return address(first, col, last, col, True) if whole else f'${letters(col)}{first}'
        parts = text.split('"')
        parts[::2] = [re.sub(r'\[@?\[?([^\[\]]+)\]?\]', cell, p) for p in parts[::2]]
        text = '"'.join(parts)
        folded = [tables.fold(n) for n in table.names]
        if tables.fold(name) in folded:
            if not truthy(args.get('overwrite')):
                raise OfficeError(f'There is already a column "{name}". Take another name, or add "overwrite":true if the user wants it replaced')
            col = table.left + 1 + folded.index(tables.fold(name))
        else:
            col = table.left + 1 + len(table.names)
        head = first - 1 if table.head else first
        area = sheet.Range(address(head, col, last, col))
        if tables.fold(name) not in folded and self.app.WorksheetFunction.CountA(area):
            raise OfficeError(f'The cells right of the table are not free ({area.Address(False, False)})')
        self._before(sheet, area)
        body = sheet.Range(address(first, col, last, col))
        body.NumberFormat = 'General'
        try:
            body.Formula = text
        except Exception as error:
            raise OfficeError(f'{com.explain(error)}. The formula became {text[:200]}') from None
        if table.head:
            if col > table.left + 1:
                sheet.Range(address(head, col - 1)).Copy()
                sheet.Range(address(head, col)).PasteSpecial(-4122)
                self.app.CutCopyMode = False
            sheet.Cells(head, col).Value2 = plain(name)
        self.app.Calculate()
        values = [v for row in self._values(body) for v in row]
        numbers, wrong = ([v for v in values if is_number(v) and not tables.is_error(v)],
                          sum(map(tables.is_error, values)))
        look = args.get('format') or ('0.0%'
                                      if numbers and re.search(r'率|占比|比例|percent|rate|ratio|margin', name, re.I)
                                      and max(map(abs, numbers)) <= 5 else
                                      '' if not numbers else '#,##0' if all(float(v).is_integer() for v in numbers)
                                      else '#,##0.00')
        if look:
            body.NumberFormat = str(look)
        sheet.Columns(col).AutoFit()
        return (f'Column {letters(col)} "{name}" on "{sheet.Name}" is filled for {len(values):,} rows with {text[:160]}; first values: ' + ', '.join(tables.ERRORS.get(v, show(v)) if tables.is_error(v) else show(v) for v in values[:3])
                + (f'; {wrong} rows give an error, wrap it in IFERROR or look at those rows' if wrong else ''))

    def op_sort(self, args):
        sheet, table = self.table(args)
        by = tables._as_list(args.get('by') or args.get('col') or args.get('column'))
        if not by:
            raise OfficeError('Say what to sort by: "by":["销售额 desc"]')
        if reports.needs_work(table):
            raise OfficeError('Not sorted: this is a report with subtotals or merged cells, and sorting would tear it apart. Use {"op":"filter","sort":[...]} to get a sorted list on a sheet of its own')
        first, last = table.top + 1, table.top + len(table.rows)
        area = sheet.Range(address(first, table.left + 1, last, table.left + len(table.names)))
        if wrong := self._misnamed(table):
            raise OfficeError(f'Not sorted: {wrong[0]}. Correct the header first')
        if area.MergeCells is not False:
            raise OfficeError('This table has merged cells, so Excel cannot sort it. Make a clean copy first with {"op":"clean"}')
        self._before(sheet, area)
        sort, told = sheet.Sort, []
        sort.SortFields.Clear()
        for item in by[:5]:
            name, down = ((item.get('col') or item.get('column') or item.get('name'),
                          item.get('order') or item.get('dir') or args.get('order')) if isinstance(item, dict)
                          else (str(item), args.get('order')))
            if not isinstance(item, dict) and fold_in(name, table.names) is None:
                cut = re.fullmatch(r'(.+?)[\s:：]*(desc|asc|降序|升序|从大到小|从小到大|倒序)', name.strip(), re.I)
                if cut:
                    name, down = cut[1], cut[2]
            down = bool(re.search(r'desc|降|从大|倒', str(down or ''), re.I))
            name = table.names[table.index(name)]
            col = table.left + 1 + table.index(name)
            sort.SortFields.Add(sheet.Range(address(first, col, last, col)), 0, 2 if down else 1)
            told.append(f'{name} {"descending" if down else "ascending"}')
        sort.SetRange(area)
        sort.Header = 2
        sort.Orientation = 1
        sort.Apply()
        return (f'Sorted {len(table.rows):,} rows on "{sheet.Name}" by {", ".join(told)}. First: '
                + ' | '.join(_cut(show(v, c.kind), 20)[:90]
                             for v, c in zip(self._values(area.Rows(1))[0], table.columns)))

    def op_replace(self, args):
        sheet, table = self.table(args)
        old, new = (str(args.get('find') or args.get('old') or ''),
                    args.get('with', args.get('new', args.get('replace', ''))))
        if not old:
            raise OfficeError('Give "find" and "with"')
        names = tables._as_list(args.get('columns') or args.get('col') or args.get('column')) or table.names
        whole, count = truthy(args.get('whole')), 0
        longer = old in str(new) and old != str(new)  # "华为" → "华为有限公司" does not lengthen what is long already

        def swap(text):
            return str(new).join(part.replace(old, str(new)) for part in text.split(str(new))) if longer else text.replace(old, str(new))
        for name in names:
            i = table.index(name)
            area = sheet.Range(address(table.top + 1, table.left + 1 + i, table.top + len(table.rows),
                                       table.left + 1 + i))
            rows, values, hits = self._contents(area), self._values(area), 0
            for row, (v,) in zip(rows, values):
                if isinstance(row[0], str) and row[0].startswith('='):
                    continue
                text = v if isinstance(v, str) else show(v).replace(',', '')
                if text and (text.strip() == old if whole or not isinstance(v, str) else swap(text) != text):
                    row[0] = typed(str(new) if whole or not isinstance(v, str) else swap(text))
                    hits += 1
            if hits:
                self._before(sheet, area)
                area.Formula = com.grid(rows)
                count += hits
        for group, why in self.unsure if count else ():
            if {tables.fold(old), tables.fold(str(new))} <= group:
                self.notes.append(f'"{old}" and "{new}" are only similar ({why}), not certainly the same. Undo it and leave them apart, or tell the user in your answer that you have put them together and why it is not certain')
        return (f'Replaced "{old}" with "{new}" in {count} cells on "{sheet.Name}"'
                + ('' if count else '. Nothing matched; look at the spelling with {"op":"find"}'))

    def op_clear(self, args):
        sheet = self.sheet(self.attach(args.get('book')), args.get('sheet'))
        if not args.get('range'):
            raise OfficeError('Say which "range" to clear')
        area = sheet.Range(str(args['range']))
        filled = int(self.app.WorksheetFunction.CountA(area))
        if filled:
            self._may_delete(sheet, f'清空 {sheet.Name} 的 {area.Address(False, False)}（{filled} 个单元格）')
        self._before(sheet, area)
        area.ClearContents()
        return f'Cleared {filled} cells in {area.Address(False, False)} on "{sheet.Name}"'

    def _may_delete(self, sheet, what):
        """Deleting is fine on sheets of this task and when the user has asked for it; else the user decides."""
        from guard import _DELETE_WORDS, _HOLD_BACK
        if not self._own(sheet) and (not _DELETE_WORDS.search(self.words())
                                     and not re.search(r'去掉|去除|剔除|清空|清洗|去重', self.words())
                                     or _HOLD_BACK.search(self.words())):
            self.permit('delete', what)

    def op_delete(self, args):
        """Rows that meet a condition, columns, a chart or a sheet."""
        book = self.attach(args.get('book'))
        if args.get('chart'):
            found = self._charts(book, args['chart'])
            if len(found) != 1:
                raise OfficeError(f'{len(found)} charts are called "{args["chart"]}"')
            self._may_delete(found[0][0], f'删除图表 {args["chart"]}')
            found[0][1].Delete()
            return f'Deleted the chart "{args["chart"]}"'
        if args.get('where'):
            sheet, table = self.table(args, book)
            if reports.needs_work(table):
                raise OfficeError('Nothing was deleted: this is a report with subtotals or merged cells, and they would be wrong afterwards. Use {"op":"filter"} with the opposite condition to get a clean list')
            picked = tables.select(table, args['where'], any_of(args))
            if not picked:
                return 'No row meets the condition; nothing was deleted'
            self._may_delete(sheet, f'从 {sheet.Name} 删除 {len(picked)} 行')
            area = sheet.Range(address(table.top + 1, table.left + 1, table.top + len(table.rows),
                                       table.left + len(table.names)))
            self._before(sheet, area)
            blocks = []
            for r in picked:
                if blocks and blocks[-1][1] == r - 1:
                    blocks[-1][1] = r
                else:
                    blocks.append([r, r])
            if len(blocks) > 3000:
                raise OfficeError('These rows are too scattered to delete one by one. Use {"op":"filter"} with the opposite condition to get a clean sheet instead')
            for a, b in reversed(blocks):
                sheet.Range(address(table.top + 1 + a, table.left + 1, table.top + 1 + b,
                                    table.left + len(table.names))).Delete(-4162)
            return f'Deleted {len(picked):,} rows from "{sheet.Name}"; {len(table.rows) - len(picked):,} are left'
        if args.get('rows') or args.get('row'):
            sheet = self.sheet(book, args.get('sheet'))
            values, row, col = self.grid(sheet)
            numbers = set()
            for item in tables._as_list(args.get('rows') or args.get('row')):
                found = re.fullmatch(r'\s*(\d{1,7})(?:\s*[-:~]\s*(\d{1,7}))?\s*', str(item))
                if not found or not row <= int(found[1]) <= int(found[2] or found[1]) < row + len(values):
                    raise OfficeError(f'"rows" are row numbers of the sheet, for example [7] or ["7-9"]; filled are the rows {row} to {row + len(values) - 1}')
                numbers |= set(range(int(found[1]), int(found[2] or found[1]) + 1))
            if len(numbers) > 3000:
                raise OfficeError('Too many rows for one step; use "where"')
            self._may_delete(sheet, f'从 {sheet.Name} 删除 {len(numbers)} 行')
            wide = max(map(len, values))
            self._before(sheet, sheet.Range(address(row, col, row + len(values) - 1, col + wide - 1)))
            for n in sorted(numbers, reverse=True):
                sheet.Range(address(n, col, n, col + wide - 1)).Delete(-4162)
            return (f'Deleted {len(numbers)} rows from "{sheet.Name}": '
                    + '; '.join(' | '.join(_cut(show(v), 20) for v in values[n - row][:5])
                                for n in sorted(numbers)[:5]))
        if args.get('columns') or args.get('column') or args.get('col'):
            sheet, table = self.table(args, book)
            names = [table.names[table.index(n)]
                     for n in tables._as_list(args.get('columns') or args.get('column') or args.get('col'))]
            self._may_delete(sheet, f'从 {sheet.Name} 删除列：{"、".join(names)}')
            top, last = table.top + 1 - table.head, table.top + len(table.rows)
            self._before(sheet, sheet.Range(address(top, table.left + 1, last, table.left + len(table.names))))
            for name in sorted(names, key=table.index, reverse=True):
                col = table.left + 1 + table.index(name)
                sheet.Range(address(top, col, last, col)).Delete(-4159)
            return f'Deleted the columns {", ".join(names)} from "{sheet.Name}"'
        if not args.get('sheet'):
            raise OfficeError('Say what to delete: "where", "rows":[7], "columns", "chart" or "sheet"')
        sheet = self.sheet(book, args['sheet'])
        if book.Worksheets.Count < 2:
            raise OfficeError('A workbook needs at least one sheet')
        name = str(sheet.Name)
        self._may_delete(sheet, f'删除整张工作表 {name}')
        self._before(sheet)
        sheet.Delete()
        self.made.discard((self.book, name))
        return (f'Deleted the sheet "{name}". This cannot be undone here'
                + ('' if (self.book, name) in self.made
                   else '; a copy of the saved file from before is in the backups folder' if str(book.Path) else ''))

    def op_format(self, args):
        """Looks of a range or column: number format, colours, widths, highlights, drop-downs, frozen header."""
        book, told = self.attach(args.get('book')), []
        names = tables._as_list(args.get('columns') or args.get('col') or args.get('column'))
        if names or not args.get('range'):
            sheet, table = self.table({k: v for k, v in args.items() if k != 'range'}, book)
            first, last = table.top + 1, table.top + len(table.rows)
            areas = [sheet.Range(address(first, table.left + 1 + table.index(n), last, table.left + 1 + table.index(n)))
                     for n in names] or \
                [sheet.Range(address(first - max(table.head, 0), table.left + 1, last, table.left + len(table.names)))]
        else:
            sheet, table = self.sheet(book, args.get('sheet')), None
            self.source = str(sheet.Name)
            areas = [sheet.Range(str(args['range']))]
        for area in areas:
            where = area.Address(False, False)
            if args.get('number') or args.get('number_format'):
                look = str(args.get('number') or args.get('number_format'))
                area.NumberFormat = {'percent': '0.0%', '百分比': '0.0%', 'money': '¥#,##0.00', '货币': '¥#,##0.00',
                                     'date': 'yyyy-mm-dd', '日期': 'yyyy-mm-dd', 'integer': '#,##0', '整数': '#,##0',
                                     'text': '@', '文本': '@'}.get(look.lower(), look)
                told.append(f'number format of {where}')
            for key, act in (('bold', lambda v: setattr(area.Font, 'Bold', truthy(v))),
                             ('italic', lambda v: setattr(area.Font, 'Italic', truthy(v))),
                             ('size', lambda v: setattr(area.Font, 'Size', max(6, min(72, float(v))))),
                             ('color', lambda v: setattr(area.Font, 'Color', rgb(v))),
                             ('fill', lambda v: setattr(area.Interior, 'Color', rgb(v))),
                             ('wrap', lambda v: setattr(area, 'WrapText', truthy(v))),
                             ('align', lambda v: setattr(area, 'HorizontalAlignment',
                                                         {'left': -4131, 'center': -4108, 'right': -4152, '居中': -4108,
                                                          '左': -4131, '右': -4152}.get(str(v).lower(), 1))),
                             ('width', lambda v: setattr(area.EntireColumn, 'ColumnWidth', max(1, min(120, float(v))))),
                             ('height', lambda v: setattr(area.EntireRow, 'RowHeight', max(5, min(300, float(v))))),
                             ('border', lambda v: (setattr(area.Borders, 'LineStyle', 1 if truthy(v) else -4142),
                                                   truthy(v) and setattr(area.Borders, 'Color', rgb('#b8c0cc')))),
                             ('fit', lambda v: truthy(v) and area.EntireColumn.AutoFit())):
                if args.get(key) is not None:
                    act(args[key])
                    told.append(f'{key} of {where}')
            if args.get('merge') is not None:
                if truthy(args['merge']) and int(self.app.WorksheetFunction.CountA(area)) > 1:
                    raise OfficeError('Not merged: more than one cell is filled, and merging would lose the others')
                self._before(sheet, area)
                area.Merge() if truthy(args['merge']) else area.UnMerge()
                told.append(f'merge of {where}')
            if args.get('highlight'):
                told.append(self._highlight(area, args['highlight'], args.get('fill_with') or '#ffd9d9'))
            if args.get('dropdown'):
                options = ([str(o).strip() for o in args['dropdown']] if isinstance(args['dropdown'], list)
                           else [str(args['dropdown'])])
                text = (','.join(options) if not (len(options) == 1 and options[0].startswith('='))
                        else formula(options[0]))
                if len(text) > 250:
                    raise OfficeError('This list is too long for a drop-down. Write it to a sheet and use "dropdown":"=Sheet!$A$2:$A$99"')
                area.Validation.Delete()
                area.Validation.Add(3, 1, 1, text)
                told.append(f'drop-down in {where}')
        if truthy(args.get('header')) and table is not None and table.head:
            head = sheet.Range(address(table.top, table.left + 1, table.top, table.left + len(table.names)))
            head.Font.Bold, head.Interior.Color = True, rgb(HEAD)
            told.append('header')
        if args.get('freeze') is not None:
            if truthy(args['freeze']):
                self.freeze(sheet, table.top if table else 1)
            else:
                self.app.ActiveWindow.FreezePanes = False
            told.append('frozen header')
        if truthy(args.get('as_table')) and table is not None:
            if sheet.ListObjects.Count:
                raise OfficeError('This sheet already has a formatted table')
            if sheet.AutoFilterMode:
                sheet.AutoFilterMode = False
            sheet.ListObjects.Add(1, sheet.Range(self.span(table, sheet=False)), None,
                                  1 if table.head else 2).TableStyle = 'TableStyleMedium2'
            told.append('table style with filter buttons')
        if not told:
            raise OfficeError('Nothing to change. Use number, bold, color, fill, size, align, width, fit, border, wrap, merge, highlight, dropdown, freeze, header or as_table')
        return f'Changed on "{sheet.Name}": ' + ', '.join(told)

    def _highlight(self, area, rule, colour):
        """Conditional formatting that follows the data: scale, bars, icons, duplicate, top 10, below average, >1000, contains 退货."""
        text, rules = str(rule).strip(), area.FormatConditions
        low = text.lower()
        if low in ('scale', 'colour scale', 'color scale', '色阶'):
            made = rules.AddColorScale(2)
            for i, c in enumerate(('#f4f9ff', '#519ced')):
                made.ColorScaleCriteria(i + 1).FormatColor.Color = rgb(c)
        elif low in ('bars', 'data bars', '数据条'):
            rules.AddDatabar().BarColor.Color = rgb('#9dc8f7')
        elif low in ('icons', '图标集'):
            rules.AddIconSetCondition()
        else:
            if low in ('duplicate', 'duplicates', '重复', '重复值', 'unique', '唯一'):
                made = rules.AddUniqueValues()
                made.DupeUnique = 0 if low in ('unique', '唯一') else 1
            elif found := re.fullmatch(r'(top|bottom|前|后)\s*(\d+)\s*(%?)', low):
                made = rules.AddTop10()
                made.TopBottom, made.Rank, made.Percent = (1 if found[1] in ('top', '前') else 0, int(found[2]),
                                                           bool(found[3]))
            elif low in ('above average', '高于平均', 'below average', '低于平均'):
                made = rules.AddAboveAverage()
                made.AboveBelow = 0 if low in ('above average', '高于平均') else 1
            elif found := re.fullmatch(r'(>=|<=|<>|=|>|<)\s*(.+)', tables.half(text)):
                value = (tables.to_number(found[2]) if tables.to_number(found[2]) is not None
                         else tables.to_date(found[2]))
                made = rules.Add(1, {'=': 3, '<>': 4, '>': 5, '<': 6, '>=': 7, '<=': 8}[found[1]],
                                 f'={value}' if value is not None else '="' + found[2].replace('"', '""') + '"')
            elif found := re.fullmatch(r'(?:contains|包含)\s*(.+)', text, re.I):
                corner = area.Cells(1, 1).Address(False, False)
                made = rules.Add(2, 1, '=ISNUMBER(SEARCH("' + found[1].replace('"', '""') + f'",{corner}))')
            else:
                raise OfficeError(f'Unknown highlight "{text}". Use scale, bars, icons, duplicate, unique, top 10, bottom 5, above average, below average, >1000, or contains 退货')
            made.Interior.Color = rgb(colour)
        return f'highlight "{text}" in {area.Address(False, False)}'

    def op_undo(self, args):
        if not self.steps:
            raise OfficeError('Nothing to undo in this task')
        path, actions = self.steps.pop()
        book = next((b for a, b in self._books() if str(b.FullName) == path), None)
        if book is None:
            raise OfficeError('The workbook of this step is no longer open')
        app = book.Application
        before = app.DisplayAlerts, app.EnableEvents
        app.DisplayAlerts = app.EnableEvents = False
        told = []
        try:
            for what, action in reversed(actions):
                action(book)
                told.append(what)
        finally:
            app.DisplayAlerts, app.EnableEvents = before
        return 'Undone: ' + ', '.join(told)

    # -- steps: tables from tables ---------------------------------------------------------------------
    def op_filter(self, args):
        """The rows that meet the conditions, on a sheet of their own, or hidden in place with Excel's own filter."""
        here = truthy(args.get('in_place'))
        sheet, table = self.table(args) if here else self.list_of(args)
        if here and reports.needs_work(table):
            raise OfficeError('This is a report with subtotals or merged cells, so Excel would hide the wrong rows. Leave "in_place" out to get a list on a new sheet')
        if here and (lost := [k for k in ('columns', 'sort', 'top') if args.get(k)]):
            raise OfficeError(f'"in_place" only hides rows, so {", ".join(lost)} is not possible with it. Leave "in_place" out to get a new sheet')
        wanted = [c if isinstance(c, tables.Condition) else tables.condition(c, table.names)
                  for c in tables._as_list(args.get('where'))]
        picked = tables.select(table, wanted, any_of(args))
        words = ('或' if any_of(args) else '，').join(map(str, wanted)) or '全部'
        if here:
            return self._filter_here(sheet, table, wanted, picked, words, any_of(args))
        cols = [table.index(n) for n in tables._as_list(args.get('columns'))] or list(range(len(table.names)))
        rows = [table.rows[r] for r in picked]
        for item in reversed(tables._as_list(args.get('sort'))):
            name = str(item)
            down = bool(re.search(r'desc|降|从大', name, re.I))
            if fold_in(name, table.names) is None:
                name = re.sub(r'[\s:：]*(desc|asc|降序|升序|从大到小|从小到大)\s*$', '', name, flags=re.I)
            i = table.index(name)
            kind = table.columns[i].kind
            filled = sorted((r for r in rows if not blank(r[i])), key=lambda r: sort_key(r[i], kind), reverse=down)
            rows = filled + [r for r in rows if blank(r[i])]
        if args.get('top'):
            rows = rows[:int(tables.to_number(args['top']))]
        if not rows:
            return f'No row of {len(table.rows):,} meets: {words}. Nothing was created. Look at the values with {{"op":"look"}}'
        made = self.new_sheet(sheet.Parent, args.get('to') or args.get('new_sheet') or '筛选结果')
        self.write_table(made, [table.names[c] for c in cols], [[row[c] for c in cols] for row in rows], table)
        total = [f'{table.names[c]} sum {show(tables.calculate([row[c] for row in rows], "sum"))}'
                 for c in cols if table.columns[c].role == 'measure'][:4]
        few = ('' if len(rows) > 12 else ':\n'
               + '\n'.join(' | '.join(_cut(show(row[c], table.columns[c].kind), 40) for c in cols) for row in rows))
        return (f'{len(rows):,} of {len(table.rows):,} rows meet: {words}. They are on the new sheet "{made.Name}"'
                + (f' ({", ".join(total)})' if total else '') + few)

    def _filter_here(self, sheet, table, wanted, picked, words, either):
        if either and len(wanted) > 1:
            raise OfficeError('Excel cannot hide rows by "any of several columns". Leave "in_place" out to get a new sheet')
        if sheet.AutoFilterMode:
            sheet.AutoFilterMode = False
        area = sheet.Range(self.span(table, sheet=False)) if table.head else None
        if area is None:
            raise OfficeError('Filter buttons need a header row')
        for c in wanted:
            i, kind = table.index(c.column) + 1, table.column(c.column).kind
            values = list(c.value) if isinstance(c.value, (list, tuple)) else [c.value]
            if c.op in ('>', '>=', '<', '<=', 'between') and kind in ('number', 'date'):
                limits = [tables.comparable(v, kind) for v in values]
                if c.op == 'between':
                    area.AutoFilter(i, f'>={min(limits)}', 1, f'<={max(limits)}')
                else:
                    area.AutoFilter(i, f'{c.op}{limits[0]}')
            elif c.op == '=':
                keep = {tables.comparable(v, kind) for v in values}
                texts = tuple(sorted({str(sheet.Cells(table.top + 1 + r, table.left + i).Text)
                                      for r in picked if tables.comparable(table.rows[r][i - 1], kind) in keep}))[:2000]
                area.AutoFilter(i, texts or ('\u0001',), 7)
            elif c.op in ('has', 'starts', 'ends') and len(values) <= 2:
                shapes = [{'has': '*%s*', 'starts': '%s*', 'ends': '*%s'}[c.op] % re.sub(r'([*?~])', r'~\1', str(v))
                          for v in values]
                area.AutoFilter(i, *([shapes[0]] if len(shapes) == 1 else [shapes[0], 2, shapes[1]]))
            elif c.op in ('empty', 'filled', '<>', 'lacks') and len(values) == 1:
                area.AutoFilter(i, {'empty': '=', 'filled': '<>', '<>': f'<>{values[0]}',
                                    'lacks': f'<>*{values[0]}*'}[c.op])
            elif c.op in ('top', 'bottom'):
                area.AutoFilter(i, str(int(c.value)), 3 if c.op == 'top' else 4)
            else:
                sheet.AutoFilterMode = False
                raise OfficeError(f'Excel cannot hide rows by "{c}". Leave "in_place" out to get a new sheet')
        shown = int(self.app.WorksheetFunction.Subtotal(103,
                                                        sheet.Range(address(table.top + 1, table.left + 1,
                table.top + len(table.rows), table.left + len(table.names))).Columns(
            next((n + 1 for n, col in enumerate(table.columns) if col.filled == len(table.rows)), 1))))
        self._undo('the filter', lambda book, name=str(sheet.Name): setattr(book.Worksheets(name), 'AutoFilterMode',
                False))
        return (f'Filtered in place on "{sheet.Name}": {words}. {shown:,} of {len(table.rows):,} rows are visible'
                + (f'; expected {len(picked):,}, so check the condition' if shown != len(picked) else ''))

    def op_clean(self, args):
        """A tidy copy: trimmed, real numbers and dates, one spelling per name, no empty, repeated or total rows."""
        sheet, table = self.list_of(args)
        rows, done = tables.tidy_rows(table, duplicates=args.get('duplicates', True) is not False, key=args.get('key'),
                                      fill=args.get('fill') if isinstance(args.get('fill'), dict) else None,
                                      drop_missing=args.get('drop_missing'))
        made = self.new_sheet(sheet.Parent, args.get('to') or args.get('new_sheet') or f'{table.where}-清洗后')
        self.write_table(made, table.names, rows, table)
        self.source = str(made.Name)
        after = tables.describe(tables.Table(table.names, rows, 1, 0, 1, 0, [], self.source),
                                {i for i, c in enumerate(table.columns) if c.kind == 'date'})
        left = [text for kind, _, _, text in tables.issues(after) if kind not in ('duplicates',)]
        return (f'Clean copy on "{made.Name}": {len(rows):,} of {len(table.rows):,} rows. Done: '
                + ('、'.join(f'{k} {n}' for k, n in done.items()) or 'nothing had to be corrected')
                + (f'. Left for a decision: {"；".join(left[:6])}' if left else '') + '. The next steps use this sheet')

    def op_join(self, args):
        """Bring columns of a second table to the first by a common key."""
        book = self.attach(args.get('book'))
        other = args.get('with') or args.get('right') or args.get('other')
        if not other:
            raise OfficeError('Say which table to add: "with":"客户表"')
        spec = other if isinstance(other, dict) else {'sheet': other}
        mine = args.get('sheet') or self.source
        _, right = self.list_of(spec, book)
        looks_right = dict(self.formats)
        _, left = self.list_of({**args, 'sheet': mine}, book)
        if truthy(args.get('fuzzy')):
            right = self._same_names(left, right, args)
        names, rows, facts = tables.join(left, right, args.get('on'), args.get('right_on'),
                                         args.get('take') or args.get('columns'),
                                         str(args.get('keep') or 'left').lower())
        made = self.new_sheet(book, args.get('to') or args.get('new_sheet') or '合并结果')
        looks = [self.look_of(left, n) if left.column(n).kind == 'number' and left.column(n).role != 'id'
                 else 'yyyy-mm-dd' if left.column(n).kind == 'date' else '' for n in left.names]
        for name in names[len(left.names):]:
            base = name if name in right.names else re.sub(r'(?:_2)+$', '', name)
            column = right.column(base)
            looks.append(looks_right.get(right.index(base), '')
                         if column.kind == 'number' and looks_right.get(right.index(base), 'General') != 'General'
                         else 'yyyy-mm-dd' if column.kind == 'date' else '')
        self.write_table(made, names, rows, looks=looks)
        missed = list(dict.fromkeys(facts['missed']))
        self.source = left.where
        return (f'Joined on the new sheet "{made.Name}": {len(rows):,} rows, {facts["matched"]:,} found a partner'
                + (f', {len(facts["missed"]):,} did not (for example {", ".join(missed[:5])})' if missed else '')
                + (f'. {facts["repeated"]} keys are double in "{right.where}"; the first was used' if facts['repeated']
                   else ''))

    def op_compare(self, args):
        """What differs between two tables: rows that only one of them has, and changed values, found by a key."""
        book = self.attach(args.get('book'))
        other = args.get('with') or args.get('right') or args.get('other')
        if not other:
            raise OfficeError('Say what to compare with: "with":"上月" (a sheet), and "on":"编号" (the column that identifies a row)')
        if isinstance(other, dict) and other.get('book'):
            _, right = self.list_of({'sheet': other.get('sheet'), 'range': other.get('range')},
                                  self.attach(other['book']))
            book = self.attach(args.get('book') or self.book)
        else:
            _, right = self.list_of(other if isinstance(other, dict) else {'sheet': other}, book)
        _, left = self.list_of({**args, 'sheet': args.get('sheet') or self.source}, book)
        names, rows, facts = tables.compare(left, right, args.get('on'), args.get('columns'))
        told = f'"{left.where}" against "{right.where}": {facts["same"]:,} rows the same, {facts["changed"]:,} changed, {facts["left"]:,} only in "{left.where}", {facts["right"]:,} only in "{right.where}"'
        if facts['twice']:
            told += f'; {facts["twice"]} keys are double and were compared only once'
        if not rows:
            return told + '. There is no difference'
        made = self.new_sheet(book, args.get('to') or args.get('new_sheet') or '差异对比')
        self.write_table(made, names, rows, tables.describe(tables.Table(names, rows), set()))
        self.source = left.where
        return (told + f'. All of it is on the new sheet "{made.Name}". First: '
                + ' / '.join(' | '.join(show(v)[:24] for v in row if not blank(v)) for row in rows[:4]))

    def op_combine(self, args):
        """Many files or sheets with the same kind of table one below the other, with a column that tells the source."""
        parts, skipped = [], []
        if args.get('files') or args.get('folder'):
            files = [self.allowed(p, reading=True) for p in tables._as_list(args.get('files'))]
            if args.get('folder'):
                folder = self.allowed(args['folder'], reading=True)
                files += sorted((p for p in folder.glob(str(args.get('pattern') or '*'))
                                 if p.suffix.lower() in ('.xlsx', '.xlsm', '.xls', '.csv')
                                 and not p.name.startswith('~$')), key=lambda p: tables.natural_text(p.name))
            files = [self.allowed(p, reading=True) for p in files][:200]
            if not files:
                raise OfficeError('No .xlsx or .csv files were found there')
            if self._books():
                self.attach(args.get('book'))
            else:
                self.op_new({})
            target, was = self.book, (self.app.ScreenUpdating, self.app.EnableEvents)
            self.app.ScreenUpdating = self.app.EnableEvents = False
            try:
                for path in files:
                    try:
                        if path.suffix.lower() == '.csv':
                            table = tables.read_table(tables.parse_text(tables.decode(path.read_bytes())))
                            if reports.needs_work(table):
                                table, told, wrong = reports.flatten(table)
                                table.where = path.name
                                self._tell_report(table, told, wrong)
                            parts.append((path.stem, table))
                            continue
                        opened = any(str(b.FullName).lower() == str(path).lower() for _, b in self._books())
                        if opened:
                            raise DataError('it is open; combine its sheet with "sheets"')
                        book = self._open(path, reading=True)
                        try:
                            before, self.book = self.book, str(book.FullName)
                            parts.append((path.stem, self.list_of({'sheet': args.get('sheet')
                                    or str(book.Worksheets(1).Name)}, book)[1]))
                        finally:
                            self.book = before
                            book.Close(False)
                    except Exception as error:
                        skipped.append(f'{path.name} ({com.explain(error) if type(error).__name__ == "COMError" else error})')
            finally:
                self.app.ScreenUpdating, self.app.EnableEvents = was
            self.book, self.source = target, None
            book = self.attach(None)
        else:
            book = self.attach(args.get('book'))
            wanted = tables._as_list(args.get('sheets'))
            sheets = ([str(book.Worksheets(i).Name) for i in range(1, book.Worksheets.Count + 1)]
                      if not wanted or wanted in (['*'], ['all'], ['全部'])
                      else [str(self.sheet(book, n).Name) for n in wanted])
            for name in sheets:
                try:
                    parts.append((name, self.list_of({'sheet': name}, book)[1]))
                except (OfficeError, DataError) as error:
                    skipped.append(f'{name} ({error})')
        if not parts:
            raise OfficeError('Nothing could be read: ' + '; '.join(skipped)[:500])
        names, folded = [], {}
        for _, table in parts:
            for name in table.names:
                if tables.fold(name) not in folded:
                    folded[tables.fold(name)] = len(names)
                    names.append(name)
        rows = []
        for origin, table in parts:
            at = [folded[tables.fold(n)] for n in table.names]
            for row in table.rows:
                new = [origin] + [None] * len(names)
                for i, value in zip(at, row):
                    new[i + 1] = (tables.to_date(value)
                                  if table.columns[table.names.index(names[i]) if names[i] in table.names
                                                   else 0].kind == 'date' and isinstance(value, str)
                                                   and tables.to_date(value) is not None else value)
                rows.append(new)
        whole = tables.Table(['来源', *names], rows)
        dates = {i + 1 for i, n in enumerate(names)
                 if any(tables.fold(c.name) == tables.fold(n) and c.kind == 'date' for _, t in parts
                        for c in t.columns)}
        tables.describe(whole, dates)
        self.formats = {}
        made = self.new_sheet(book, args.get('to') or args.get('new_sheet') or '汇总数据')
        self.write_table(made, whole.names, rows, whole)
        self.source = str(made.Name)
        odd = [f'{origin} lacks {", ".join(n for n in names if tables.fold(n) not in map(tables.fold, t.names))}'
               for origin, t in parts if len(t.names) < len(names)]
        return (f'Combined {len(parts)} tables with {len(rows):,} rows on the new sheet "{made.Name}": '
                + ', '.join(f'{o} {len(t.rows):,}' for o, t in parts)[:500]
                + (f'. Different columns: {"; ".join(odd)[:300]}' if odd else '')
                + (f'. NOT read: {"; ".join(skipped)[:400]}' if skipped else ''))

    # -- summaries -------------------------------------------------------------------------------------
    def _live(self, summary, table, sheet_name, row, col):
        """The formulas behind a summary, or None when some value cannot be written as one."""
        if len(table.rows) * max(1, len(summary.cells)) > 25_000_000:
            return None
        names = {'sum': 'SUMIFS', 'avg': 'AVERAGEIFS', 'max': 'MAXIFS', 'min': 'MINIFS', 'count': 'COUNTIFS'}
        if (any(m.how not in names for m in summary.measures)
                or any(k.unit == 'weekday' for k in (*summary.keys, *filter(None, [summary.across])))):
            return None

        def criterion(key, made, cell):
            place, (_, label, low, high) = self.span(table, key.column), made
            column = table.column(key.column)
            # "2025-01" as a text, as our own summaries write it
            if low is not None and cell and column.kind == 'date' and column.odd == column.filled:
                return f'{place},{cell}'
            if low is not None:
                return f'{place},">={low}",{place},"<{high}"'
            if label == tables.EMPTY:
                return f'{place},""'
            if table.column(key.column).kind == 'number' and is_number(label):
                return f'{place},{cell}'
            text = re.sub(r'([*?~])', r'~\1', str(label))
            return (f'{place},{cell}' if text == label and not re.match(r'[<>=]', text) and cell
                    else f'{place},"=' + text.replace('"', '""') + '"')
        rows, last = [], len(summary.groups)
        for r, group in enumerate(summary.groups):
            line = [b[1] for b in group]
            fixed = (','.join(criterion(k, b, f'${letters(col + i)}{row + 1 + r}')
                             for i, (k, b) in enumerate(zip(summary.keys, group)))
                             if group[0][1] != '其他' or group[0][2] is not None else None)
            for head in (summary.columns or [None]):
                for m in summary.measures:
                    at = letters(col + len(line))
                    if fixed is None:
                        if m.how not in ('sum', 'count') or head is not None:
                            return None
                        whole = (f'SUM({self.span(table, m.column)})' if m.how == 'sum'
                                 else f'ROWS({self.span(table, summary.keys[0].column)})' if m.column == '*'
                                 else f'COUNTA({self.span(table, m.column)})')
                        line.append(f'={whole}-SUM({at}{row + 1}:{at}{row + last - 1})' if last > 1 else f'={whole}')
                        continue
                    tests = fixed + (',' + criterion(summary.across, head,
                                                     f'{at}${row}' if len(summary.measures) == 1 else '')
                                                     if head is not None else '')
                    if m.how == 'count':
                        line.append(f'=COUNTIFS({tests}'
                                    + ('' if m.column == '*' else f',{self.span(table, m.column)},"<>"') + ')')
                    else:
                        call = f'{names[m.how]}({self.span(table, m.column)},{tests})'
                        line.append(f'={call}' if m.how == 'sum' else f'=IFERROR({call},"")')
            rows.append(line)
        return rows

    def block(self, sheet, row, col, summary, table, live=True):
        """Write a summary at a place, with formulas when they give exactly the calculated values. Returns (rows, columns, live)."""
        head, rows = summary.matrix()
        self.put(sheet, row, col, [head] + rows)
        looks = [''] * len(summary.keys) + [('#,##0' if m.how in ('count', 'distinct')
                                             else self.look_of(table, m.column)
                                             if m.how != 'avg' or '%' in self.look_of(table, m.column) else '#,##0.00')
                                            for _ in (summary.columns or [None]) for m in summary.measures]
        lines = self._live(summary, table, str(sheet.Name), row, col) if live and rows else None
        good = False
        if lines:
            keys = len(summary.keys)
            area = sheet.Range(address(row + 1, col + keys, row + len(rows), col + len(head) - 1))
            values = [r[keys:] for r in rows]
            try:
                area.Formula = com.grid([r[keys:] for r in lines])
                self.app.Calculate()
                good = all(close(a, b) for x, y in zip(self._values(area), values) for a, b in zip(x, y))
            except Exception:
                good = False
            if not good:  # for example numbers stored as text, which SUMIFS leaves out
                area.Value2 = com.grid(values)
        self.dress(sheet, row, col, len(rows) + 1, len(head), looks)
        return len(rows), len(head), good

    def op_summary(self, args):
        """A summary table: groups in rows, optionally a second column across, totals, shares, growth and running sums."""
        sheet, table = self.data(args)
        rows = args.get('rows') or args.get('by') or args.get('group')
        values = args.get('values') or args.get('value') or args.get('y')
        flags = [f for f in ('share', 'growth', 'yoy', 'running') if truthy(args.get(f))]
        if flags and (args.get('cols') or args.get('columns')):
            raise OfficeError(f'{", ".join(flags)} is not possible together with "cols". Put both columns in "rows", or ask with {{"op":"query"}}')
        summary = tables.summarize(table, rows, values or [], args.get('cols') or args.get('columns'),
                                   where=args.get('where'), any_of=any_of(args),
                                   sort=args.get('sort') or ('key' if {'growth', 'yoy'} & set(flags) else None),
                                   top=tables.to_number(args.get('top')), others=truthy(args.get('others')), per=args.get('per'))
        if not summary.groups:
            raise OfficeError('No row meets the conditions')
        if len(summary.groups) > 5000 or len(summary.columns) > 200:
            raise OfficeError(f'That gives {len(summary.groups):,} rows and {len(summary.columns)} columns. Group by something with fewer values')
        beside = [part for flag in flags for part in self._beside(summary, table, flag)]  # refused before a sheet is made
        checked = self._add_up(summary, table, args)
        made = self.new_sheet(sheet.Parent,
                              args.get('to') or args.get('new_sheet')
                              or ('、'.join(k.column for k in summary.keys) + '汇总'))
        count, wide, live = self.block(made, 1, 1, summary, table, live=not args.get('where'))
        keys, bottom = len(summary.keys), count + 1
        additive = all(m.how in ('sum', 'count') for m in summary.measures)
        extra = wide
        for n, title, look, lines in beside:
            extra += 1
            c = letters(keys + 1 + n)
            self.put(made, 1, extra, [[summary.measures[n].title + title]])
            self.put(made, 2, extra, [[text and text.format(c=c, r=r, e=bottom)] for r, text in enumerate(lines, 2)], live=True)
            made.Range(address(2, extra, bottom, extra)).NumberFormat = look
        ratios, more = args.get('ratios') or args.get('calc') or {}, []
        if ratios and (summary.columns or not isinstance(ratios, dict)):
            raise OfficeError('"ratios" is {"name":"=[a]/[b]"} and works without "cols"')
        with_total = args.get('total', True) is not False and additive and count > 1
        for name, text in ratios.items():
            def cell(found):
                word = tables.fold(found[1])
                at = next((n for n, m in enumerate(summary.measures)
                           if word in (tables.fold(m.column), tables.fold(m.title))
                           or m.column == '*' and word in ('*', '笔数', '行数', 'count')), None)
                if at is None:
                    raise OfficeError(f'"{found[1]}" in the ratio "{name}" is not among the "values" of this summary: '
                                      + ', '.join(m.column for m in summary.measures))
                return f'{letters(keys + 1 + at)}\0'
            text = formula(re.sub(r'\[([^\]]+)\]', cell, str(text)).replace('\0', '2'))[1:]
            text = re.sub(r'(?<![A-Za-z$])([A-Z]{1,2})2(?!\d)', '\\1\0', text)
            extra += 1
            self.put(made, 1, extra, [[str(name)]])
            last = bottom + with_total
            self.put(made, 2, extra, [[f'=IFERROR({text},"")'.replace('\0', str(r))] for r in range(2, last + 1)],
                     live=True)
            percent = re.search(r'率|比|占|%|share|margin|rate', str(name), re.I)
            made.Range(address(2, extra, last, extra)).NumberFormat = '0.0%' if percent else '#,##0.00'
            more.append((str(name), extra, bool(percent)))
        if extra > wide:
            self.dress(made, 1, 1, bottom, extra)
        if with_total:
            line = (['以上合计' if summary.cut else '合计'] + [None] * (keys - 1)
                    + [f'=SUM({letters(c)}2:{letters(c)}{bottom})' for c in range(keys + 1, wide + 1)])
            self.put(made, bottom + 1, 1, [line], live=True)
            for c in range(keys + 1, wide + 1):
                made.Cells(bottom + 1, c).NumberFormat = made.Cells(2, c).NumberFormat
            made.Range(address(bottom + 1, 1, bottom + 1, extra)).Font.Bold = True
        self.freeze(made, 1, keys)
        head, body = summary.matrix()
        body, percents = [list(line) for line in body], set()
        if more:
            self.app.Calculate()
        for name, col, percent in more:
            head = [*head, name]
            got = made.Range(address(2, col, bottom, col)).Value2
            for line, (v,) in zip(body, got if isinstance(got, tuple) else ((got,),)):
                line.append(v)
            if percent:
                percents.add(len(head) - 1)
        said = lambda v, c: f'{v:.2%}' if c in percents and is_number(v) else show(v)
        shown = [' | '.join(said(v, c) for c, v in enumerate(line)) for line in body[:MOST_SHOWN]]
        ends = []
        if 1 < len(body) <= 16 and not summary.columns:
            for n, m in enumerate(summary.measures):  # the figures that a report needs next
                line = [r[keys + n] for r in body]
                if m.how not in ('sum', 'count') or not all(map(is_number, line)) or min(line) < 0 or not sum(line):
                    continue
                names, total = [' '.join(show(v) for v in r[:keys]) for r in body], summary.whole.get(n) or sum(line)
                if keys == 1 and summary.keys[0].unit in ('day', 'week', 'month', 'quarter', 'year'):
                    if any(a[0][3] != b[0][2] for a, b in zip([*summary.groups], [*summary.groups][1:])):
                        continue  # a month without data in between, or another order: the change would be one over several months
                    ends.append(f'{head[keys + n]}: total {show(total)}; change from the one before: '
                                + ', '.join(f'{k} {b / a - 1:+.2%}' for k, a, b in zip(names[1:], line, line[1:]) if a))
                else:
                    ends.append(f'{head[keys + n]}: total {show(total)}; shares: '
                                + ', '.join(f'{k} {v / total:.2%}' for k, v in zip(names, line)))
        if len(body) > 2 and not summary.columns:
            for c in range(keys, len(head)):
                line = [(r[c], ' '.join(show(v) for v in r[:keys])) for r in body if is_number(r[c])]
                if len(line) > 2:
                    top, low = max(line, key=lambda v: v[0]), min(line, key=lambda v: v[0])
                    ends.append(f'{head[c]}: highest {top[1]} ({said(top[0], c)}), lowest {low[1]} ({said(low[0], c)})')
        if summary.cut:
            ends.insert(0, f'{summary.cut} smaller groups are not shown; all of them together: '
                        + ', '.join(f'{summary.measures[n].title} {show(v)}' for n, v in summary.whole.items()))
        for n, key in enumerate(summary.keys):
            if any(g[n][1] == tables.EMPTY for g in summary.groups):
                ends.append(f'Rows without {key.column} are in the group {tables.EMPTY}. If they belong to the name above them, make a clean copy first: {{"op":"clean","fill":{{"{key.column}":"previous"}}}}')
        self.origin(made, f'来源：{self.span(table).replace("$", "")}' + (f'\n条件：{conditions_text(args, table)}' if args.get('where') else ''))
        ends += checked
        return (f'Summary on the new sheet "{made.Name}": {count} groups of "{table.where}", '
                + ('linked to the data by formulas' if live else 'as fixed values')
                + (f', where {conditions_text(args, table)}' if args.get('where') else '')
                + '\n' + ' | '.join(map(str, head))[:300] + '\n' + '\n'.join(shown)[:2600]
                + (f'\n... {len(body) - MOST_SHOWN} more, get them with {{"op":"read","sheet":"{made.Name}"}}'
                   if len(body) > MOST_SHOWN else '')
                + ('\n' + '\n'.join(ends[:10]) if ends else ''))

    @staticmethod
    def _beside(summary, table, flag):
        """[(measure, title, number format, a formula for each row or None)] for shares, changes and running sums."""
        names, last = list(summary.groups), summary.keys[-1]
        fits = [n for n, m in enumerate(summary.measures) if m.how in ('sum', 'count') or flag in ('growth', 'yoy')]
        if not fits:
            raise OfficeError(f'"{flag}" needs a sum or a count, not {", ".join(m.title for m in summary.measures)}')
        if flag == 'share':
            return [(n, '占比', '0.0%', [f'=IFERROR({{c}}{{r}}/{summary.whole[n]!r},"")' if summary.cut
                                       else '=IFERROR({c}{r}/SUM({c}$2:{c}${e}),"")'] * len(names)) for n in fits]
        if flag == 'running':
            starts, seen = [], {}
            for r, name in enumerate(names, 2):
                if name[:-1] in seen and names[r - 3][:-1] != name[:-1]:
                    raise OfficeError('"running" needs the groups one after the other. Leave "sort" out, or group by one column')
                starts.append(seen.setdefault(name[:-1], r))
            return [(n, '累计', Excel.look_of_measure(table, summary.measures[n]), [f'=SUM({{c}}${s}:{{c}}{{r}})' for s in starts]) for n in fits]
        years, title = flag == 'yoy', '同比' if flag == 'yoy' else '环比'
        if last.unit in ('weekday', 'hour') or last.step or years and last.unit == 'week':
            raise OfficeError(f'"{flag}" needs months, quarters, years or days, for example "rows":["日期:month"]')
        spots, before = {}, []
        for r, name in enumerate(names, 2):
            order, label, low, high = name[-1]
            if last.unit:
                if low is None:  # rows without a date
                    before.append(None)
                    continue
                here, prior = low, tables._add_months(low, -12) if years else None
                if not years:
                    prior = {'day': low - 1, 'week': low - 7}.get(last.unit)
                    prior = tables._add_months(low, -{'month': 1, 'quarter': 3, 'year': 12}[last.unit]) if prior is None else prior
            elif is_number(label) and float(label).is_integer():
                here, prior = (None, int(label), '年'), (None, int(label) - 1, '年')
                if not (1900 <= label <= 2100 or 1 <= label <= 53 and not years):
                    raise OfficeError(f'"{flag}" needs a column of time as the last one in "rows", and {last.column} is none')
            else:
                here = reports.period(label)
                if here is None and label != tables.EMPTY:
                    raise OfficeError(f'"{flag}" needs a column of time as the last one in "rows", and "{show(label)}" in {last.column} is none')
                prior = here and reports.earlier(here, years)
            spots[name[:-1], here] = r
            before.append((name[:-1], prior) if prior is not None else None)
        lines = [spots.get(b) for b in before]
        if not any(lines):
            raise OfficeError(f'There is nothing to compare with: no {"same period a year before" if years else "period before"} is among the rows'
                              + (' (the periods do not tell their year)' if years and not last.unit else '') + '. Leave it out, or widen "where"')
        return [(n, title, '0.0%;[Red]-0.0%', [p and f'=IF(N({{c}}{p})>0,{{c}}{{r}}/{{c}}{p}-1,"")' for p in lines]) for n in fits]

    @staticmethod
    def look_of_measure(table, measure):
        numbers = [] if measure.how == 'count' or measure.column == '*' else [v for v in tables.numbers_of(table, measure.column) if v is not None]
        return '#,##0' if all(float(v).is_integer() for v in numbers) else '#,##0.00'

    @staticmethod
    def _add_up(summary, table, args):
        """The second way to the same totals: straight down the column, without groups. Cells that are no numbers are told."""
        rows, good, left = [r for r in tables.select(table, args.get('where'), any_of(args)) if not all(map(blank, table.rows[r]))], [], []
        for n, m in enumerate(summary.measures):
            if m.column == '*' or m.how == 'count':
                straight = len(rows) if m.column == '*' else sum(not blank(table.rows[r][table.index(m.column)]) for r in rows)
            else:
                i, numbers = table.index(m.column), []
                for r in rows:
                    number = tables.to_number(table.rows[r][i])
                    if number is not None:
                        numbers.append(number)
                    elif not blank(table.rows[r][i]):
                        left.append(f'{address(table.top + 1 + r, table.left + 1 + i)} ({show(table.rows[r][i])[:20]})')
                straight = math.fsum(numbers)
            if m.how not in ('sum', 'count'):
                continue
            groups = summary.whole.get(n) if summary.cut else math.fsum(v for (_, _, k), v in summary.cells.items() if k == n and v is not None)
            if abs(groups - straight) > 1e-6 * max(1, abs(straight)):
                raise OfficeError(f'Nothing was written: the groups add up to {show(groups)}, but the column {m.title} to {show(straight)}')
            good.append(f'{m.title} {show(tables.clean_float(straight))}')
        left = list(dict.fromkeys(left))
        return ([f'Checked: all groups together give the same as the whole column: {", ".join(good)}'] if good else []) + (
            [f'NOT in the figures, because they are no numbers: {", ".join(left[:8])}' + (f' and {len(left) - 8} more' if len(left) > 8 else '')
             + '. Tell the user'] if left else [])

    def op_pivot(self, args):
        """Excel's own pivot table, which the user can rearrange with the mouse, with slicers if wanted."""
        sheet, table = self.data(args)
        if not table.head:
            raise OfficeError('A pivot table needs a header row')
        book, functions = sheet.Parent, {'sum': -4157, 'count': -4112, 'avg': -4106, 'max': -4136, 'min': -4139,
                                         'std': -4155}
        fields = {}
        for part, place in (('rows', 1), ('cols', 2), ('filters', 3)):
            for raw in tables._as_list(args.get(part) or (args.get('by') if part == 'rows' else None)):
                key = tables.key_of(raw, table)
                asked = (isinstance(raw, dict) and raw.get('by')
                         or not isinstance(raw, dict) and fold_in(str(raw), table.names) is None)
                fields[key.column] = (place, key.unit
                                      if table.column(key.column).kind == 'date' and (asked or key.unit != 'day')
                                      else '')
        measures = ([tables.measure_of(raw, table) for raw in tables._as_list(args.get('values') or args.get('value'))]
                    or [tables.Measure('*', 'count')])
        if any(m.how not in functions for m in measures):
            raise OfficeError('A pivot table cannot calculate distinct or median. Use {"op":"summary"} for that')
        head = sheet.Range(address(table.top, table.left + 1, table.top, table.left + len(table.names)))
        titles = [str(v) if not blank(v) else '' for v in self._values(head)[0]]
        if '' in titles or len({t.lower() for t in titles}) < len(titles):
            raise OfficeError('The header has empty or repeated names, so Excel refuses a pivot table. Make a clean copy first with {"op":"clean"}')
        for name, (place, unit) in fields.items():
            column = table.column(name)
            if unit and place != 3 and column.odd:
                raise OfficeError(f'{column.odd} dates in "{name}" are stored as text, so Excel cannot group them. Make a clean copy first with {{"op":"clean"}}')
            # days that show as 45,931
            if unit and place != 3 and not is_date_format(self.formats.get(table.index(name), '')):
                col = table.left + 1 + table.index(name)
                sheet.Range(address(table.top + 1, col, table.top + len(table.rows), col)).NumberFormat = 'yyyy-mm-dd'
        made = self.new_sheet(book, args.get('to') or args.get('new_sheet') or '透视表')
        cache = book.PivotCaches().Create(1, self.span(table))
        pivot = cache.CreatePivotTable(made.Range('A4'), f'透视表{int(time.time() * 1000) % 100000}')
        notes = []
        for name, (place, unit) in fields.items():
            field = pivot.PivotFields(titles[table.index(name)])
            field.Orientation = place
        for m in measures:
            name = (titles[table.index(m.column)] if m.column != '*'
                    else titles[next(i for i, c in enumerate(table.columns)
                                     if c.filled == max(x.filled for x in table.columns))])
            data = pivot.AddDataField(pivot.PivotFields(name), ('行数' if m.column == '*' else m.title) + ' ',
                                      functions[m.how])
            data.NumberFormat = '#,##0' if m.how == 'count' else self.look_of(table, m.column)
        for name, (place, unit) in fields.items():
            if unit and place != 3:
                try:
                    spans = tuple(u == unit or u == 'year' and unit in ('month', 'quarter')
                                  for u in ('second', 'minute', 'hour', 'day', 'month', 'quarter', 'year'))
                    pivot.PivotFields(titles[table.index(name)]).DataRange.Cells(1, 1).Group(True, True, 1, spans)
                except Exception:
                    notes.append(f'{name} could not be grouped by {unit}')
        pivot.RowAxisLayout(1)
        pivot.TableStyle2 = 'PivotStyleLight16'
        for i, name in enumerate(tables._as_list(args.get('slicers'))):
            slicer = book.SlicerCaches.Add2(pivot, titles[table.index(name)]).Slicers.Add(made)
            slicer.Top, slicer.Left, slicer.Width, slicer.Height = (20 + i * 170,
                    float(pivot.TableRange2.Left) + float(pivot.TableRange2.Width) + 24, 150, 160)
            notes.append(f'slicer for {name}')
        made.Range('A1').Value2 = args.get('title') or '数据透视表'
        made.Range('A1').Font.Size, made.Range('A1').Font.Bold = 14, True
        area = pivot.TableRange1
        lines = [' | '.join(show(v)[:20] for v in row) for row in self._values(area)[:12]]
        return (f'Pivot table on the new sheet "{made.Name}", {area.Address(False, False)}'
                + (f' ({"; ".join(notes)})' if notes else '') + ':\n' + '\n'.join(lines)[:1200])

    # -- charts ----------------------------------------------------------------------------------------
    def op_chart(self, args):
        """A chart from the data. Groups and sums are made on the way, on the sheet 图表数据."""
        book = self.attach(args.get('book'))
        if args.get('change') or args.get('name') and not (args.get('x') or args.get('y')):
            return self._change_chart(book, args)
        kind = KINDS.get(re.sub(r'\s+', '',
                                str(args.get('kind') or args.get('type') or args.get('chart') or '')).lower())
        if kind is None:
            raise OfficeError('Unknown chart. Use ' + ', '.join(sorted(set(KINDS.values()) - {''})))
        _, table = self.data(args, book)
        ys = tables._as_list(args.get('y') or args.get('values') or args.get('value'))
        x = args.get('x') or args.get('rows') or args.get('category')
        x = x[0] if isinstance(x, list) and x else x
        spec = self._plan(table, kind, x, ys, args)
        data = self._data_sheet(book)
        target = self._chart_sheet(book, args)
        chart = self._make(target, data, table, spec, args)
        return self._report(chart, target)

    def _data_sheet(self, book):
        for i in range(1, book.Worksheets.Count + 1):
            name = str(book.Worksheets(i).Name)
            if (self.book, name) in self.made and re.fullmatch(r'图表数据\d*', name):
                return book.Worksheets(i)
        return self.new_sheet(book, '图表数据', show_it=False)

    def _chart_sheet(self, book, args):
        """(sheet, left, top, width, height) in points: a named place, or the next free one on the sheet 图表."""
        wide, high = float(args.get('width') or 480), float(args.get('height') or 290)
        name = args.get('on') or args.get('to') or args.get('new_sheet')
        sheet = None
        if name:
            try:
                sheet = self.sheet(book, name)
            except OfficeError:
                sheet = self.new_sheet(book, name)
        else:
            for i in range(1, book.Worksheets.Count + 1):
                if ((self.book, str(book.Worksheets(i).Name)) in self.made
                        and re.fullmatch(r'图表\d*', str(book.Worksheets(i).Name))):
                    sheet = book.Worksheets(i)
            sheet = sheet or self.new_sheet(book, '图表')
        sheet.Activate()
        if args.get('at'):
            spot = sheet.Range(str(args['at']))
            return sheet, float(spot.Left), float(spot.Top), wide, high
        boxes = [(float(c.Left), float(c.Top), float(c.Width), float(c.Height))
                 for c in (sheet.ChartObjects(n) for n in range(1, sheet.ChartObjects().Count + 1))]
        used = sheet.UsedRange
        filled = int(self.app.WorksheetFunction.CountA(used)) > 0
        left = (float(used.Left) + float(used.Width) + 24 if filled and not self._own(sheet) or filled and not boxes
                else 16)
        if boxes:
            left = min(b[0] for b in boxes)
        for n in range(200):
            x, y = left + (n % 2) * (wide + 16), 16 + n // 2 * (high + 16)
            if all(x >= b[0] + b[2] or x + wide <= b[0] or y >= b[1] + b[3] or y + high <= b[1] for b in boxes):
                return sheet, x, y, wide, high
        return sheet, left, 16, wide, high

    def _plan(self, table, kind, x, ys, args):
        """What exactly to draw: a kind, the summary or columns behind it and the names for title and axes."""
        by, where, top = (args.get('by') or args.get('series') or args.get('cols'), args.get('where'),
                          tables.to_number(args.get('top')))
        if kind in ('scatter', 'bubble'):
            names = [table.names[table.index(n)]
                     for n in ([x] if x else []) + [y if not isinstance(y, dict) else y.get('col') for y in ys]]
            if len(names) < 2:
                names = [c.name for c in tables.measures(table)][:3 if kind == 'bubble' else 2]
            if len(names) < 2 or kind == 'bubble' and len(names) < 3:
                raise OfficeError(f'A {kind} chart needs {"three" if kind == "bubble" else "two"} columns of numbers')
            return dict(kind=kind, names=names, by=by, where=where)
        if kind == 'histogram':
            name = (table.names[table.index(ys[0] if ys else x if x else tables.measures(table)[0].name)]
                    if ys or x or tables.measures(table) else None)
            if name is None or table.column(name).kind != 'number':
                raise OfficeError('A histogram needs a column of numbers')
            return dict(kind=kind, names=[name], bins=args.get('bins'), where=where)
        if kind == 'box':
            y = table.names[table.index(ys[0] if ys else tables.measures(table)[0].name)]
            return dict(kind=kind, names=[y], x=x, where=where)
        if kind == 'gantt':
            names = [table.names[table.index(n)] for n in ([x] if x else []) + list(ys)]
            if len(names) != 3:
                raise OfficeError('A gantt chart needs "x":"任务" and "y":["开始日期","结束日期"]')
            return dict(kind=kind, names=names, where=where)
        if not x:
            time_column = (next(iter(tables.by_role(table, 'time')), None)
                           if kind in ('', 'line', 'area', 'stackedarea') else None)
            group = (time_column or next(iter(tables.groups(table)), None)
                     or next(iter(tables.by_role(table, 'group', 'id', 'text')), None))
            if group is None:
                raise OfficeError('Say what goes along the axis: "x":"地区"')
            x = group.name
        if not ys:
            main = tables.measures(table)
            ys = [main[0].name] if main else ['*']
        key = tables.key_of(x, table)
        if kind == '':
            many = table.column(key.column).distinct
            kind = ('line' if key.unit and key.unit != 'weekday' or key.step else 'bar'
                    if many > 8 or max((len(show(v)) for v in table.values(key.column)[:200]), default=0) > 6
                    else 'column')
            if by and kind == 'bar':
                kind = 'stackedbar'
        kind = 'stackedarea' if by and kind == 'area' else kind
        if kind == 'heatmap' and not by:
            other = next((c for c in tables.groups(table) if c.name != key.column), None)
            if other is None:
                raise OfficeError('A heatmap needs a second column: "by":"产品"')
            by = other.name
        if kind in ('pie', 'doughnut') and not top:
            top = 6
        if kind in ('bar', 'column', 'pareto', 'funnel') and not top and not key.unit and not key.step:
            top = 20
        many_lines = (by and table.column(tables.key_of(by, table).column).distinct > 8
                      and not table.column(tables.key_of(by, table).column).kind == 'date')
        if many_lines and kind != 'heatmap':
            ranked = tables.summarize(table, [by], ys[:1], where=where, top=7)
            keep = [b[0][1] for b in ranked.groups]
            where = tables._as_list(where) + [{'col': tables.key_of(by, table).column, 'op': '=', 'value': keep}]
        plainly = (not by and not where and not key.unit and not key.step
                   and table.column(key.column).distinct == len(table.rows) and all(
            fold_in(str(y), table.names) is not None for y in ys if not isinstance(y, dict)))
        order = args.get('sort') or ('key'
                                     if by and kind in ('line', 'area', 'stackedarea')
                                     or plainly and kind in ('waterfall', 'line', 'area', 'radar') else None)
        if plainly and order == 'key':  # as it stands on the sheet
            order = None
            summary = tables.summarize(table, [x], ys, top=top)
            place = {b: rows[0] for b, rows in summary.groups.items()}
            summary.groups = type(summary.groups)(sorted(summary.groups.items(), key=lambda p: place[p[0]]))
        else:
            summary = tables.summarize(table, [x], ys, by, where=where, any_of=any_of(args) and not many_lines,
                                       sort=order, top=top, others=kind in ('pie', 'doughnut'))
        if not summary.groups:
            raise OfficeError('No row meets the conditions')
        # the largest first, so that a name has the same colour in every chart
        if (summary.across and not summary.across.unit and not summary.across.step and kind != 'heatmap'
            and not all(is_number(h[1]) for h in summary.columns)):
            weight = {h: sum(summary.cells[g, h, 0] or 0 for g in summary.groups) for h in summary.columns}
            summary.columns.sort(key=lambda h: -weight[h])
        return dict(kind=kind, summary=summary, where=where, cut=many_lines)

    def _free_column(self, data):
        used = data.UsedRange
        if used.Rows.Count * used.Columns.Count == 1 and used.Value2 is None:
            return 1
        return int(used.Column) + int(used.Columns.Count) + 1

    def _make(self, target, data, table, spec, args):
        """Write the numbers of the chart and draw it."""
        sheet = target[0]
        kind, col = spec['kind'], self._free_column(data)
        rows = tables.select(table, spec.get('where')) if spec.get('where') else list(range(len(table.rows)))
        if kind == 'heatmap':
            return self._heatmap(sheet, table, spec['summary'], args)
        parts, options = [], dict(legend=False, labels=False)
        title = args.get('title')
        if kind in ('scatter', 'bubble'):
            names = spec['names']
            groups = {}
            by = table.index(spec['by']) if spec.get('by') else None
            for r in rows:
                values = [tables.to_number(table.rows[r][table.index(n)]) for n in names]
                if all(v is not None for v in values):
                    groups.setdefault(show(table.rows[r][by]) if by is not None else names[1], []).append(values)
            if not groups:
                raise OfficeError('These columns have no rows with numbers in both')
            chosen = sorted(groups.items(), key=lambda p: -len(p[1]))[:3]
            for name, points in chosen:
                self.put(data, 1, col, [[f'{name} {names[0]}' if by is not None else names[0],
                                         name if by is not None else names[1], *names[2:]]] + points[:30000])
                end = min(len(points), 30000) + 1
                parts.append((f'={quoted(str(data.Name))}{address(1, col + 1, fixed=True)}',
                              data.Range(address(2, col, end, col)), data.Range(address(2, col + 1, end, col + 1)),
                              data.Range(address(2, col + 2, end, col + 2)) if kind == 'bubble' else None))
                col += len(names) + 1
            pairs = [p for _, points in chosen for p in points]
            r = tables.correlation([p[0] for p in pairs], [p[1] for p in pairs])
            options.update(legend=by is not None, x_title=names[0], y_title=names[1],
                           trend=args.get('trend', kind == 'scatter' and len(pairs) >= 8) is not False
                           and kind == 'scatter',
                           told=f'{len(pairs):,} points' + (f', correlation {r:.2f}' if r is not None else '')
                           + (f'; only the 3 largest of {len(groups)} groups are shown' if len(groups) > 3 else ''))
            title = title or f'{names[1]}与{names[0]}的关系'
            looks = [self.look_of(table, names[0]), self.look_of(table, names[1])]
        elif kind == 'histogram':
            name = spec['names'][0]
            numbers = [v for v in (tables.to_number(table.rows[r][table.index(name)]) for r in rows) if v is not None]
            if not numbers:
                raise OfficeError(f'{name} has no numbers')
            bins = tables.histogram(numbers, tables.to_number(spec.get('bins')))
            self.put(data, 1, col, [[f'{name}区间', '行数']]
                     + [[f'{show(a).replace(",", "")}-{show(b).replace(",", "")}', n] for a, b, n in bins])
            parts = [('行数', data.Range(address(2, col, len(bins) + 1, col)),
                      data.Range(address(2, col + 1, len(bins) + 1, col + 1)), None)]
            options.update(gap=6, labels=len(bins) <= 12, x_title=name, y_title='行数',
                           told=f'{len(numbers):,} values in {len(bins)} ranges; most ({max(b[2] for b in bins)}) in {show(max(bins, key=lambda b: b[2])[0])}-{show(max(bins, key=lambda b: b[2])[1])}')
            title, looks = title or f'{name}的分布', ['', '#,##0']
        elif kind == 'box':
            return self._box(target, data, col, table, spec, rows, title)
        elif kind == 'gantt':
            return self._gantt(target, data, col, table, spec, rows, title)
        else:
            summary = spec['summary']
            count, width, live = self.block(data, 1, col, summary, table, live=not spec.get('where'))
            names = summary.matrix()[0]
            measure = summary.measures[0]
            looks = ['', '#,##0' if measure.how in ('count', 'distinct') else self.look_of(table, measure.column)]
            if kind == 'pareto':
                self.put(data, 1, col + width, [['累计占比']])
                c = letters(col + 1)
                self.put(data, 2, col + width, [[f'=SUM({c}$2:{c}{r})/SUM({c}$2:{c}${count + 1})']
                                                for r in range(2, count + 2)], live=True)
                data.Range(address(2, col + width, count + 1, col + width)).NumberFormat = '0%'
                names, width = [*names, '累计占比'], width + 1
            if kind == 'waterfall':
                return self._waterfall(target, data, col, summary, count, title, looks[1])
            if kind == 'funnel':
                return self._funnel(target, data, col, summary, count, title, looks[1])
            for c in range(1, width):
                parts.append((f'={quoted(str(data.Name))}{address(1, col + c, fixed=True)}',
                              data.Range(address(2, col, count + 1, col)),
                              data.Range(address(2, col + c, count + 1, col + c)), None))
            title = title or heading(summary, share=kind in ('pie', 'doughnut'))
            options.update(legend=len(parts) > 1 and kind not in ('pie', 'doughnut') or kind in ('pie', 'doughnut'),
                           labels=len(parts) == 1 and count <= 12 and kind not in ('line', 'area')
                           or kind in ('pie', 'doughnut'),
                           told=('linked to the data' if live else 'fixed values')
                           + ('; only the 7 largest groups are shown' if spec.get('cut') else ''))
            if kind == 'combo' and len(parts) < 2:
                raise OfficeError('A combo chart needs two values: "y":["销售额:sum","利润率:avg"]')
        return self._draw(target, kind, parts, title, looks, **options)

    def _blank_chart(self, sheet, kind, left, top, wide, high):
        """An empty chart. With a cell of a table selected, Excel guesses series, and after deleting those it takes no new ones."""
        sheet.Activate()
        view = self.app.ActiveWindow
        row, col = view.ScrollRow, view.ScrollColumn
        sheet.Range('XFD1048576').Select()
        shape = sheet.Shapes.AddChart2(-1, kind, left, top, wide, high)
        sheet.Range('A1').Select()
        view.ScrollRow, view.ScrollColumn = row, col
        name, where = str(shape.Name), str(sheet.Name)
        self._undo(f'the chart "{name}"', lambda book: book.Worksheets(where).ChartObjects(name).Delete())
        return shape, shape.Chart, shape.Chart.SeriesCollection()

    def _draw(self, target, kind, parts, title, looks, legend=False, labels=False, trend=False, gap=60, x_title='',
              y_title='', told=''):
        sheet, left, top, wide, high = target
        base = {'combo': 'column', 'pareto': 'column', 'histogram': 'column'}.get(kind, kind)
        shape, chart, series = self._blank_chart(sheet, XL[base], left, top, wide, high)
        self._clothe(chart, title, False)  # before the series, because it sets the colour of every text
        biggest = 0.0
        for i, (name, across, values, sizes) in enumerate(parts):
            line = series.NewSeries()
            if sizes is not None:
                line.ChartType = 15
            line.XValues, line.Values, line.Name = across, values, name
            if sizes is not None:
                line.BubbleSizes = '=' + quoted(str(sizes.Worksheet.Name)) + sizes.Address(True, True)
            numbers = [abs(v) for v in line.Values if is_number(v)]
            own_axis = (kind == 'pareto' or kind == 'combo'
                        and (max(numbers, default=0) > 5 * biggest or max(numbers, default=0) * 5 < biggest
                             or '%' in looks[1]))
            biggest = max([biggest, *numbers]) if not (kind in ('combo', 'pareto') and i and own_axis) else biggest
            colour = rgb(SERIES[i % len(SERIES)])
            second = kind in ('combo', 'pareto') and i == len(parts) - 1
            if second:
                line.ChartType = 65
                if own_axis:  # two values of about the same size belong on one axis, where they can be compared
                    line.AxisGroup = 2
            if base in ('line', 'radar', 'scatter') or second:
                if base != 'scatter':
                    line.Format.Line.ForeColor.RGB, line.Format.Line.Weight = colour, 2.25
                many = len(numbers) > 25 and base != 'scatter'
                line.MarkerStyle = -4142 if many else 8
                if not many:
                    line.MarkerSize, line.MarkerBackgroundColor, line.MarkerForegroundColor = (6
                            if base == 'scatter' or second else 5, colour,
                            colour if base != 'scatter' else rgb('#ffffff'))
            elif base in ('pie', 'doughnut'):
                for n in range(1, len(numbers) + 1):
                    point = line.Points(n)
                    point.Format.Fill.ForeColor.RGB = rgb(SERIES[n - 1] if n <= 7 and not (n == len(numbers) and n == 7)
                                                          else '#b8c0cc')
                    point.Format.Line.ForeColor.RGB, point.Format.Line.Weight = rgb('#ffffff'), 1.5
            else:
                line.Format.Fill.ForeColor.RGB = colour
            if labels:
                line.HasDataLabels = True
                mark = line.DataLabels()
                if base in ('pie', 'doughnut'):
                    mark.ShowPercentage, mark.ShowValue, mark.NumberFormat = True, False, '0.0%'
                    if base == 'pie':
                        mark.Position = 2
                    else:
                        mark.Font.Color = rgb('#ffffff')
                else:
                    mark.NumberFormat = axis_format(biggest, looks[1]).replace('0%', '0.0%')
                if base == 'line' and len(parts) == 1:  # beside the line, not on it
                    for n, below in enumerate(tables.below(list(line.Values)), 1):
                        if below:
                            line.Points(n).DataLabel.Position = 1
                mark.Font.Size = 9
                if base != 'doughnut':
                    mark.Font.Color = rgb(SOFT)
            if trend:
                fit = line.Trendlines().Add(-4132)
                fit.DisplayRSquared, fit.Format.Line.ForeColor.RGB, fit.Format.Line.Weight = (len(parts) == 1,
                        colour if len(parts) > 1 else rgb(SOFT), 1.25)
        self._legend(chart, legend)
        if base == 'doughnut':
            chart.ChartGroups(1).DoughnutHoleSize = 58
        if base not in ('pie', 'doughnut', 'radar'):
            if base not in ('line', 'area', 'stackedarea', 'scatter', 'bubble'):
                chart.ChartGroups(1).GapWidth = gap
                if base in ('stacked', 'stacked100', 'stackedbar'):
                    chart.ChartGroups(1).Overlap = 100
            value, category = chart.Axes(2), chart.Axes(1)
            value.TickLabels.NumberFormat = '0%' if base == 'stacked100' else axis_format(biggest, looks[1])
            value.MajorGridlines.Format.Line.ForeColor.RGB = rgb(RULE)
            value.Format.Line.Visible = False
            if base in ('scatter', 'bubble'):
                across = [abs(v) for v in chart.SeriesCollection(1).XValues if is_number(v)]
                category.TickLabels.NumberFormat = ('General' if max(across, default=0) < 1e5 and '%' not in looks[0]
                                                    else axis_format(max(across), looks[0]))
                if base == 'bubble':
                    chart.ChartGroups(1).BubbleScale = 35
                    for n in range(1, len(parts) + 1):
                        chart.SeriesCollection(n).Format.Fill.Transparency = .35
                category.HasMajorGridlines = False
            else:
                category.TickLabels.NumberFormatLinked = False
            for axis, text in ((category, x_title), (value, y_title)):
                axis.TickLabels.Font.Size, axis.TickLabels.Font.Color = 9, rgb(SOFT)
                if text:
                    axis.HasTitle = True
                    axis.AxisTitle.Text, axis.AxisTitle.Font.Size, axis.AxisTitle.Font.Bold, axis.AxisTitle.Font.Color = text, 9, False, rgb(SOFT)
            if base in ('bar', 'stackedbar'):
                category.ReversePlotOrder = True
                value.TickLabelPosition = -4127  # at the bottom, since the axis has moved to the top with the order
                category.TickLabelSpacing = 1
            if kind in ('combo', 'pareto') and own_axis:
                other = chart.Axes(2, 2)
                other.TickLabels.Font.Size, other.TickLabels.Font.Color = 9, rgb(SOFT)
                if kind == 'pareto':
                    other.MinimumScale, other.MaximumScale, other.TickLabels.NumberFormat = 0, 1, '0%'
                    value.MinimumScale = 0
        return shape, told

    def _legend(self, chart, legend):
        chart.HasLegend = bool(legend)
        if legend:
            chart.Legend.Position, chart.Legend.Font.Size, chart.Legend.Font.Color = -4107, 9, rgb(SOFT)

    def _clothe(self, chart, title, legend):
        chart.ChartArea.Format.TextFrame2.TextRange.Font.Size = 9
        chart.ChartArea.Font.Name = FONT
        chart.ChartArea.Format.Line.ForeColor.RGB = rgb(RULE)
        chart.HasTitle = bool(title)
        if title:
            chart.ChartTitle.Text = str(title)[:120]
            chart.ChartTitle.Font.Size, chart.ChartTitle.Font.Bold, chart.ChartTitle.Font.Color = 13, True, rgb(INK)
        self._legend(chart, legend)

    def _stacks(self, target, title, base, cats, stacks, look, legend=False, gap=45):
        """Bars made of stacked parts; a part without a colour is invisible and only lifts the others."""
        sheet, left, top, wide, high = target
        shape, chart, series = self._blank_chart(sheet, base, left, top, wide, high)
        for name, values, colour, label in stacks:
            line = series.NewSeries()
            line.XValues, line.Values, line.Name = cats, values, name
            if colour is None:
                line.Format.Fill.Visible = line.Format.Line.Visible = False
            else:
                line.Format.Fill.ForeColor.RGB = rgb(colour)
            if label:
                line.HasDataLabels = True
                line.DataLabels().NumberFormat = label
                line.DataLabels().Font.Size, line.DataLabels().Font.Color = 9, rgb(INK)
        self._clothe(chart, title, legend)
        chart.ChartGroups(1).Overlap, chart.ChartGroups(1).GapWidth = 100, gap
        value = chart.Axes(2)
        value.TickLabels.NumberFormat = look
        value.MajorGridlines.Format.Line.ForeColor.RGB = rgb(RULE)
        value.Format.Line.Visible = False
        chart.Axes(1).TickLabels.Font.Color = value.TickLabels.Font.Color = rgb(SOFT)
        return shape, chart

    def _waterfall(self, target, data, col, summary, count, title, look):
        """Steps up and down from zero to a total. The invisible part may lie below zero, so both sides are calculated."""
        values = [summary.cells[g, None, 0] or 0 for g in summary.groups]
        c, first = letters(col + 1), col + 3
        end = count + 2
        lines = [['步骤', '起点', '增加', '减少', '合计']]
        run = 0
        for i, (group, v) in enumerate(zip(summary.groups, values)):
            r = i + 2
            before = f'SUM({c}$1:{c}{r - 1})'
            lines.append([group[0][1], f'=MAX(0,MIN({before},{before}+{c}{r}))', f'=MAX({c}{r},0)', f'=MAX(-{c}{r},0)',
                          None])
            run += v
            if run < 0:
                raise OfficeError('This waterfall would go below zero, which cannot be shown clearly. Use a column chart')
        lines.append(['合计', None, None, None, f'=SUM({c}2:{c}{count + 1})'])
        self.put(data, 1, first, [[plain(v) if i == 0 else v for i, v in enumerate(line)] for line in lines], live=True)
        data.Range(address(2, first + 1, end, first + 4)).NumberFormat = look
        area = lambda n: data.Range(address(2, first + n, end, first + n))
        label = axis_format(max(run, *map(abs, values)), look)
        hide = label.replace('[=0]0;', '[=0]"";') if label.startswith('[=0]') else f'{label};-{label};'
        shape, _ = self._stacks(target, title or f'{summary.measures[0].title}构成', 52, area(0),
                                [('起点', area(1), None, None), ('增加', area(2), SERIES[0], hide),
                                 ('减少', area(3), SERIES[1], hide), ('合计', area(4), '#9aa5b1', hide)], label)
        return shape, f'{count} steps, total {show(run)}'

    def _funnel(self, target, data, col, summary, count, title, look):
        c, first = letters(col + 1), col + 3
        self.put(data, 1, first, [['阶段', '留白', '数量', '占第一步']]
                 + [[plain(g[0][1]), f'=(MAX({c}$2:{c}${count + 1})-{c}{i + 2})/2', f'={c}{i + 2}',
                     f'={c}{i + 2}/{c}$2'] for i, g in enumerate(summary.groups)], live=True)
        data.Range(address(2, first + 3, count + 1, first + 3)).NumberFormat = '0.0%'
        area = lambda n: data.Range(address(2, first + n, count + 1, first + n))
        shape, chart = self._stacks(target, title or f'{summary.keys[0].title}漏斗', 58, area(0),
                                    [('留白', area(1), None, None), ('数量', area(2), SERIES[0], '#,##0')], '#,##0', gap=12)
        chart.Axes(1).ReversePlotOrder = True
        chart.Axes(2).HasMajorGridlines = False
        chart.Axes(1).Format.Line.Visible = False
        chart.Axes(2).Delete()
        chart.SeriesCollection(2).DataLabels().Font.Color = rgb('#ffffff')
        values = [summary.cells[g, None, 0] or 0 for g in summary.groups]
        return (shape, f'{count} stages, {show(values[0])} to {show(values[-1])}'
                + (f' ({values[-1] / values[0]:.1%} are left)' if values[0] else ''))

    def _box(self, target, data, col, table, spec, rows, title):
        name, x = spec['names'][0], spec.get('x')
        i, groups = table.index(name), {}
        at = table.index(x) if x else None
        for r in rows:
            v = tables.to_number(table.rows[r][i])
            if v is not None:
                groups.setdefault(show(table.rows[r][at]) if at is not None else name, []).append(v)
        chosen = sorted(groups.items(), key=lambda p: -len(p[1]))[:12]
        if not chosen:
            raise OfficeError(f'{name} has no numbers')
        lines = [['分组', '下四分位', '到中位数', '到上四分位', '下须', '上须', '中位数', '个数']]
        for group, numbers in chosen:
            low, mid, high = tables.quartiles(numbers)
            reach = 1.5 * (high - low)
            inside = [v for v in numbers if low - reach <= v <= high + reach]
            lines.append([group, low, mid - low, high - mid, low - min(inside), max(inside) - high, mid, len(numbers)])
        if min(min(n) for _, n in chosen) < 0:
            raise OfficeError('A box chart of negative numbers cannot be drawn here. Use a histogram')
        self.put(data, 1, col, lines)
        end = len(lines)
        area = lambda n: data.Range(address(2, col + n, end, col + n))
        look = axis_format(max(max(n) for _, n in chosen), self.look_of(table, name))
        shape, chart = self._stacks(target, title or f'{name}的分布' + (f'（按{x}）' if x else ''), 52, area(0),
                                    [('下四分位', area(1), None, None), ('下四分位到中位数', area(2), '#84b9f3', None),
                                     ('中位数到上四分位', area(3), SERIES[0], None)], look)
        whisker = lambda n: '=' + quoted(str(data.Name)) + address(2, col + n, end, col + n, True)
        chart.SeriesCollection(1).ErrorBar(1, 3, -4114, 0, whisker(4))
        chart.SeriesCollection(3).ErrorBar(1, 2, -4114, whisker(5))
        return (shape, f'{len(chosen)} groups; medians: '
                + ', '.join(f'{line[0]} {show(line[6])}' for line in lines[1:7]))

    def _gantt(self, target, data, col, table, spec, rows, title):
        task, start, end = (table.index(n) for n in spec['names'])
        lines = []
        for r in rows:
            a, b = (tables.comparable(table.rows[r][i], 'date') for i in (start, end))
            if a is not None and b is not None and b >= a:
                lines.append([show(table.rows[r][task]), a, b - a + 1])
        if not lines:
            raise OfficeError('No row has a start and an end date')
        lines = sorted(lines, key=lambda line: line[1])[:60]
        self.put(data, 1, col, [['任务', '开始', '天数']] + lines)
        last = len(lines) + 1
        data.Range(address(2, col + 1, last, col + 1)).NumberFormat = 'yyyy-mm-dd'
        area = lambda n: data.Range(address(2, col + n, last, col + n))
        target = (*target[:4], max(target[4], len(lines) * 17 + 80))
        shape, chart = self._stacks(target, title or '项目进度', 58, area(0),
                                    [('开始', area(1), None, None), ('天数', area(2), SERIES[0], '0"天"')], 'm/d')
        chart.SeriesCollection(2).DataLabels().Font.Color = rgb('#ffffff')
        chart.Axes(1).ReversePlotOrder = True
        chart.Axes(1).TickLabelSpacing = 1
        chart.Axes(2).TickLabelPosition = -4127
        chart.Axes(2).MinimumScale, chart.Axes(2).MaximumScale = (min(line[1] for line in lines),
                max(line[1] + line[2] for line in lines))
        return shape, f'{len(lines)} tasks from {show(lines[0][1], "date")}'

    def _heatmap(self, sheet, table, summary, args):
        """Coloured cells, which stay readable numbers."""
        row = 3
        used = sheet.UsedRange
        if int(self.app.WorksheetFunction.CountA(used)) or sheet.ChartObjects().Count:
            sheet = self.new_sheet(sheet.Parent, '热力图')
        count, wide, _ = self.block(sheet, row, 1, summary, table, live=not args.get('where'))
        sheet.Range('A1').Value2 = plain(args.get('title') or heading(summary))
        sheet.Range('A1').Font.Size, sheet.Range('A1').Font.Bold = 14, True
        area = sheet.Range(address(row + 1, 2, row + count, wide))
        made = area.FormatConditions.AddColorScale(2)
        made.ColorScaleCriteria(1).FormatColor.Color, made.ColorScaleCriteria(2).FormatColor.Color = (rgb('#f1f7ff'),
                rgb('#519ced'))
        area.HorizontalAlignment, area.RowHeight = -4108, 24
        cells = [(v, g[0][1], c[1]) for (g, c, _), v in summary.cells.items() if v is not None]
        best = max(cells, key=lambda p: p[0])
        return None, f'Heatmap on the sheet "{sheet.Name}" with {count} × {wide - 1} cells; the highest is {show(best[1])} / {show(best[2])} with {show(best[0])}'

    def _report(self, made, target):
        shape, told = made
        if shape is None:
            return told
        chart, sheet = shape.Chart, target[0]
        count = chart.SeriesCollection().Count
        points = len(chart.SeriesCollection(1).Values) if count else 0
        if not count or not points:
            raise OfficeError('The chart stayed empty. Check the columns with {"op":"look"}')
        text = f'Chart "{shape.Name}" ({chart.ChartTitle.Text if chart.HasTitle else "no title"}) is on the sheet "{sheet.Name}" with {count} series of {points} points'
        first = chart.SeriesCollection(count if str(chart.SeriesCollection(1).Name) in ('起点', '留白', '开始') else 1)
        pairs = [(show(x), v) for x, v in zip(first.XValues, first.Values) if is_number(v)]
        if count == 1 and 1 < len(pairs) <= 400 and 'correlation' not in told and 'points' not in told:
            high, low = max(pairs, key=lambda p: p[1]), min(pairs, key=lambda p: p[1])
            text += f'; highest {high[0]} {show(high[1])}, lowest {low[0]} {show(low[1])}'
        return text + (f'; {told}' if told else '')

    def _change_chart(self, book, args):
        name = args.get('change') if isinstance(args.get('change'), str) else args.get('name')
        found = self._charts(book, name)
        if len(found) != 1:
            raise OfficeError(f'{len(found)} charts are called "{name}". There are: '
                              + ', '.join(f'{c.Name} ({c.Chart.ChartTitle.Text})' if c.Chart.HasTitle else str(c.Name)
                                          for _, c in self._charts(book))[:400])
        sheet, holder = found[0]
        chart, told = holder.Chart, []
        kind = KINDS.get(str(args.get('kind') or '').strip().lower())
        if kind:
            if kind not in XL:
                raise OfficeError(f'An existing chart cannot become a {kind}. Make a new one')
            chart.ChartType = XL[kind]
            told.append(f'kind {kind}')
        if args.get('title'):
            chart.HasTitle = True
            chart.ChartTitle.Text = str(args['title'])[:120]
            told.append('title')
        if args.get('labels') is not None:
            for i in range(1, chart.SeriesCollection().Count + 1):
                chart.SeriesCollection(i).HasDataLabels = truthy(args['labels'])
            told.append('labels')
        if args.get('legend') is not None:
            chart.HasLegend = truthy(args['legend'])
            told.append('legend')
        if args.get('at'):
            spot = sheet.Range(str(args['at']))
            holder.Left, holder.Top = spot.Left, spot.Top
            told.append(f'place {args["at"]}')
        for key, name in (('width', 'Width'), ('height', 'Height')):
            if args.get(key):
                setattr(holder, name, max(80, min(2000, float(args[key]))))
                told.append(key)
        if not told:
            raise OfficeError('Nothing to change: give kind, title, labels, legend, at, width or height')
        return f'Changed {", ".join(told)} of the chart "{holder.Name}"'

    # -- relationship diagrams -------------------------------------------------------------------------
    def op_relation(self, args):
        """A diagram of boxes and lines from two columns of a table, or from edges that are given."""
        graph, words = self.graph(args)
        book = self.attach(args.get('book'))
        kind, boxes = graphs.layout(graph, args.get('kind') or args.get('layout'))
        sheet = self.new_sheet(book, args.get('to') or args.get('new_sheet') or '关系图')
        title = args.get('title') or '关系图'
        sheet.Range('A1').Value2 = plain(title)
        sheet.Range('A1').Font.Size, sheet.Range('A1').Font.Bold = 14, True
        lines = draw_graph(sheet.Shapes, graph, kind, boxes, 24, 60, directed=args.get('directed'))
        self.app.ActiveWindow.ScrollRow = self.app.ActiveWindow.ScrollColumn = 1
        wide = max(x + w for x, _, w, _ in boxes.values()) + 60
        self.app.ActiveWindow.Zoom = int(max(40, min(100, 100 * float(self.app.ActiveWindow.UsableWidth) / wide)))
        return f'Diagram ({kind}) on the new sheet "{sheet.Name}" with {len(graph.names)} boxes and {lines} lines{words}'

    def graph(self, args):
        edges, words = args.get('edges') or args.get('links'), ''
        if not edges:
            if not args.get('from') or not args.get('to_column') and not args.get('target') and not args.get('and'):
                raise OfficeError('Give "edges":[["张三","李四","合作"]], or two columns of the table: "from":"供应商","target":"产品" (and "weight":"金额")')
            _, table = self.list_of(args)
            a, b = (table.index(args['from']),
                    table.index(args.get('target') or args.get('to_column') or args.get('and')))
            label = table.index(args['label']) if args.get('label') else None
            weight = table.index(args['weight']) if args.get('weight') else None
            edges = [[table.rows[r][a], table.rows[r][b], show(table.rows[r][label]) if label is not None else '',
                      table.rows[r][weight] if weight is not None else None]
                      for r in tables.select(table, args.get('where'), any_of(args))]
        graph = graphs.Graph(edges, args.get('nodes') or ())
        if len(graph.names) < 2 or not graph.edges:
            raise OfficeError('There are no connections to draw')
        if graph.dropped:
            words = f'. Too many to read, so {graph.dropped[0]} weak boxes and {graph.dropped[1]} weak lines were left out; narrow it down with "where"'
        degree = graph.degree()
        top = sorted(degree, key=lambda n: -degree[n])[:3]
        return graph, f'; most connected: {", ".join(f"{n} {degree[n]}" for n in top)}' + words

    # -- the whole analysis ----------------------------------------------------------------------------
    def op_analyze(self, args):
        """One step from a table to an analysis: figures, findings, charts and the summaries behind them."""
        sheet, table = self.data(args)
        book = sheet.Parent
        found = tables.issues(table)
        bad = [i for i in found if i[0] in ('stored as text', 'empty rows', 'duplicates', 'totals inside', 'spellings',
                                            'spaces')]
        cleaned = ''
        if bad and args.get('clean', True) is not False:  # sums over untidy data would be wrong
            cleaned = self.op_clean({'sheet': table.where, **({'range': args['range']} if args.get('range') else {}),
                                     'duplicates': args.get('duplicates', True)})
            sheet, table = self.table({'sheet': self.source}, book)
        columns = tables.measures(table)
        wanted = [table.names[table.index(str(n).split(':')[0])]
                  for n in tables._as_list(args.get('values') or args.get('y') or args.get('value'))]
        main = wanted[0] if wanted else columns[0].name if columns else None
        if main is None or table.column(main).kind != 'number':
            raise OfficeError('This table has no column of numbers to analyse. Count rows instead: {"op":"summary","rows":["地区"]}')
        dims = ([table.names[table.index(n)] for n in tables._as_list(args.get('rows') or args.get('by'))]
                or [c.name for c in tables.groups(table)][:3])
        when = next((c.name for c in tables.by_role(table, 'time')), None)
        dims = [d for d in dims if d != when][:3]
        how = 'avg' if table.column(main).role == 'rate' else 'sum'
        value, others = {'col': main, 'how': how}, [c.name for c in columns if c.name != main]
        title = args.get('title') or f'{table.where.removesuffix("-清洗后")} 数据分析'
        page = self.new_sheet(book, args.get('to') or args.get('new_sheet') or '数据分析')
        data = self.new_sheet(book, '分析数据', show_it=False)
        page.Activate()
        for c in range(1, 14):
            page.Columns(c).ColumnWidth = 10.5 if c > 1 else 2
        page.Range('B2').Value2 = plain(title)
        page.Range('B2').Font.Size, page.Range('B2').Font.Bold = 18, True
        days = [d for d in (tables.comparable(v, 'date') for v in table.values(when)) if d is not None] if when else []
        page.Range('B3').Value2 = (f'数据来自工作表「{table.where}」，{len(table.rows):,} 行'
                                   + (f'，{show(min(days), "date").split()[0]} 至 {show(max(days), "date").split()[0]}'
                                      if days else ''))
        page.Range('B3').Font.Color = rgb(SOFT)
        # Figures at the top, linked to the data.
        look = self.look_of(table, main)
        cards = [(f'{main}{"平均" if how == "avg" else "合计"}',
                  f'={"AVERAGE" if how == "avg" else "SUM"}({self.span(table, main)})',
                  axis_format(abs(tables.calculate(table.values(main), how) or 0), look)),
                 ('数据行数', f'=ROWS({self.span(table, main)})', '#,##0')]
        if how == 'sum':
            cards.append((f'每行平均{main}', f'=AVERAGE({self.span(table, main)})',
                          look if '%' in look else '#,##0'
                          if abs(tables.calculate(table.values(main), 'avg') or 0) >= 1000 else '#,##0.0'))
        for name in others:
            if len(cards) < 4:
                rate = table.column(name).role == 'rate'
                cards.append((f'{name}{"平均" if rate else "合计"}',
                              f'={"AVERAGE" if rate else "SUM"}({self.span(table, name)})',
                              self.look_of(table, name) if rate
                              else axis_format(abs(tables.calculate(table.values(name), 'sum') or 0),
                                               self.look_of(table, name))))
        for i, (word, text, form) in enumerate(cards[:4]):
            c = 2 + i * 3
            for row, size, bold, ink in ((5, 9, False, SOFT), (6, 18, True, INK)):
                cell = page.Range(address(row, c, row, c + 1 + (i < 3 and 0)))
                cell.Merge()
                cell.Font.Size, cell.Font.Bold, cell.Font.Color, cell.HorizontalAlignment = size, bold, rgb(ink), -4131
                cell.Interior.Color = rgb('#f4f7fb')
            page.Cells(5, c).Value2, page.Cells(6, c).Formula = plain(word), text
            page.Cells(6, c).NumberFormat = form
        page.Rows(6).RowHeight = 30
        page.Range('B8').Value2 = '主要发现'
        page.Range('B8').Font.Bold, page.Range('B8').Font.Size = True, 12
        words = tables.findings(table, main, dims, when)
        for i, text in enumerate(words):
            area = page.Range(address(9 + i, 2, 9 + i, 13))
            area.Merge()
            area.WrapText, area.VerticalAlignment = True, -4108
            page.Cells(9 + i, 2).Value2 = plain('• ' + text)
            page.Rows(9 + i).RowHeight = 18 if sum(2 if ord(c) > 0x2E7F else 1 for c in text) < 125 else 34
        # Charts in two columns, each from a summary on the second sheet.
        plans, notes = [], []
        if when:
            plans.append(('line', when, [value], None, None))
        for n, dim in enumerate(dims):
            many = table.column(dim).distinct
            plans.append(('bar' if many > 6 else 'column', dim, [value], None, 15))
            if n == 0 and how == 'sum' and many <= 6 and all((v or 0) >= 0 for v in tables.numbers_of(table, main)):
                plans.append(('doughnut', dim, [value], None, None))
        if when and dims and table.column(dims[0]).distinct <= 8:
            plans.append(('line', when, [value], dims[0], None))
        if len(dims) > 1 and table.column(dims[1]).distinct <= 8 and how == 'sum':
            plans.append(('stacked' if table.column(dims[0]).distinct <= 8 else 'stackedbar', dims[0], [value], dims[1],
                          15))
        first = 10 + len(words)
        left, top = float(page.Cells(first, 2).Left), float(page.Cells(first, 2).Top) + 6
        wide = (float(page.Cells(1, 14).Left) - left - 14) / 2
        high, made = 250.0, []
        singles = ([('histogram', None, [main], None, None)]
                   + ([('scatter', others[0], [main], None, None)]
                      if others and table.column(others[0]).kind == 'number' else []))
        for kind, x, ys, by, limit in (plans + singles)[:8]:
            try:
                spec = self._plan(table, kind, x, ys, {'by': by, 'top': limit})
                shape, _ = self._make((page, left + (len(made) % 2) * (wide + 14), top + len(made) // 2 * (high + 14),
                                       wide, high), data, table, spec, {})
                made.append(str(shape.Chart.ChartTitle.Text))
            except (OfficeError, DataError) as error:
                notes.append(f'{kind} chart left out: {error}')
        if found:
            place = data.UsedRange
            col = int(place.Column) + int(place.Columns.Count) + 1
            self.put(data, 1, col, [['数据质量问题']] + [[i[3]] for i in found])
            data.Cells(1, col).Font.Bold = True
            data.Columns(col).ColumnWidth = 60
        page.Activate()
        page.Range('A1').Select()
        self.app.ActiveWindow.ScrollRow = 1
        setup = page.PageSetup
        setup.Orientation, setup.Zoom, setup.FitToPagesWide, setup.FitToPagesTall = 1, False, 1, 1
        self.source = table.where
        return ((cleaned + '\n' if cleaned else '')
                + f'Analysis on the new sheet "{page.Name}" (numbers behind it on "{data.Name}"): {len(made)} charts: {"; ".join(made)}'
                + (f'. {"; ".join(notes)}' if notes else '') + '\nFindings: ' + ' '.join(words))


def tones(graph, kind):
    """(groups, colour of every box)"""
    groups = list(dict.fromkeys(g for g in graph.group.values() if g))
    if groups:
        return groups, {n: SERIES[groups.index(graph.group[n]) % len(SERIES)] if graph.group.get(n) in groups
                        else '#7a8696' for n in graph.names}
    # Without groups the two sides, or the best connected boxes, get a colour of their own.
    sources, degree = {e[0] for e in graph.edges}, graph.degree()
    strong = set(sorted(degree, key=lambda n: -degree[n])[:max(1, len(degree) // 8)])
    return groups, {n: SERIES[0] if (n in sources if kind == 'sides' else n in strong) else SERIES[2] if kind == 'sides'
                    else '#7a8696' for n in graph.names}


def picture_graph(graph, kind, boxes, path, directed=None, zoom=3):
    """The same diagram as a PNG file, for Word, whose lines cannot be tied to boxes. Returns its size in points."""
    from PIL import Image, ImageDraw, ImageFont
    groups, tone = tones(graph, kind)
    top = 26 if groups else 6
    wide, high = max(x + w for x, _, w, _ in boxes.values()) + 12, max(y + h for _, y, _, h in boxes.values()) + top + 6
    picture = Image.new('RGB', (round(wide * zoom), round(high * zoom)), '#ffffff')
    draw = ImageDraw.Draw(picture)

    def font(size):
        try:
            return ImageFont.truetype('msyh.ttc', round(size * zoom))
        except OSError:
            return ImageFont.load_default(round(size * zoom))
    text, small = font(10.5), font(8.5)

    def at(x, y):
        return (x + 6) * zoom, (y + top) * zoom

    def side(box, number):  # 1 top, 2 left, 3 bottom, 4 right
        x, y, w, h = box
        return {1: (x + w / 2, y), 2: (x, y + h / 2), 3: (x + w / 2, y + h), 4: (x + w, y + h / 2)}[number]
    weights = [abs(e[3]) for e in graph.edges if e[3] is not None]
    heavy, arrows = max(weights, default=0), directed if isinstance(directed, bool) else kind in ('tree', 'flow')
    sideways, notes = kind == 'tree' and graphs.is_sideways(graph, boxes), []
    for a, b, label, weight in graph.edges:
        out, into, spots = graphs.route(a, b, boxes, kind, sideways)
        p, q = side(boxes[a], out), side(boxes[b], into)
        line = [p, q]
        if kind in ('tree', 'flow') and out in (1, 3) and into in (1, 3):
            line = [p, (p[0], (p[1] + q[1]) / 2), (q[0], (p[1] + q[1]) / 2), q]
        elif kind in ('tree', 'flow') and out in (2, 4) and into in (2, 4):
            line = [p, ((p[0] + q[0]) / 2, p[1]), ((p[0] + q[0]) / 2, q[1]), q]
        thick = 1 + 3.5 * abs(weight) / heavy if weight is not None and heavy else 1.25
        draw.line([at(*s) for s in line], fill='#9aa5b1', width=max(1, round(thick * zoom)), joint='curve')
        if arrows:
            (x1, y1), (x2, y2) = next(((s, line[-1]) for s in line[-2::-1] if s != line[-1]), (p, q))
            size = math.hypot(x2 - x1, y2 - y1) or 1
            dx, dy = (x2 - x1) / size * 6, (y2 - y1) / size * 6
            draw.polygon([at(x2, y2), at(x2 - dx - dy * .45, y2 - dy + dx * .45),
                          at(x2 - dx + dy * .45, y2 - dy - dx * .45)], fill='#9aa5b1')
        word = label or (short(weight) if weight is not None and len(graph.edges) <= 24 else '')
        if word and len(graph.edges) <= 60:
            notes.append((word, spots))
    for name in graph.names:
        x, y, w, h = boxes[name]
        draw.rounded_rectangle([at(x, y), at(x + w, y + h)], radius=5 * zoom, fill=tint(tone[name], .86),
                               outline=tone[name], width=round(1.25 * zoom))
        lines, now = [], ''
        for sign in name:
            if now and draw.textlength(now + sign, text) > (w - 8) * zoom:
                lines.append(now)
                now = ''
            now += sign
        lines = (lines + [now])[:3]
        for i, part in enumerate(lines):
            draw.text((at(x + w / 2, 0)[0], at(0, y + h / 2 + (i - (len(lines) - 1) / 2) * 13)[1]), part, fill=INK,
                      font=text, anchor='mm')
    taken = [(x, y, x + w, y + h) for x, y, w, h in boxes.values()]
    for word, spots in notes:
        half = draw.textlength(word, small) / zoom / 2 + 2
        spot = next((s for s in spots if not any(s[0] - half < r and s[0] + half > l and s[1] - 6 < d and s[1] + 6 > u
                                                 for l, u, r, d in taken)), None)
        if spot:
            taken.append((spot[0] - half, spot[1] - 6, spot[0] + half, spot[1] + 6))
            draw.rectangle([at(spot[0] - half, spot[1] - 6), at(spot[0] + half, spot[1] + 6)], fill='#ffffff')
            draw.text(at(*spot), word, fill=SOFT, font=small, anchor='mm')
    x = 6 * zoom
    for i, name in enumerate(groups[:8]):
        draw.ellipse([x, 6 * zoom, x + 8 * zoom, 14 * zoom], fill=SERIES[i])
        draw.text((x + 12 * zoom, 10 * zoom), name, fill=SOFT, font=small, anchor='lm')
        x += 22 * zoom + draw.textlength(name, small)
    picture.save(path, dpi=(72 * zoom, 72 * zoom))
    return wide, high


def draw_graph(shapes, graph, kind, boxes, left, top, scale=1.0, directed=None):
    """Boxes and lines on an Excel sheet or a PowerPoint slide. Returns the number of lines."""
    groups, tone = tones(graph, kind)
    made = {}
    for name in graph.names:
        x, y, w, h = (v * scale for v in boxes[name])
        box = shapes.AddShape(5, left + x, top + y, w, h)
        box.Fill.ForeColor.RGB, box.Line.ForeColor.RGB, box.Line.Weight = (rgb(tint(tone[name], .86)), rgb(tone[name]),
                1.25)
        text = box.TextFrame2
        text.MarginLeft = text.MarginRight = 4 * scale
        text.MarginTop = text.MarginBottom = 2 * scale
        text.VerticalAnchor = 3
        text.TextRange.Text = name
        text.TextRange.Font.Size, text.TextRange.Font.Fill.ForeColor.RGB = max(6, 10.5 * scale), rgb(INK)
        text.TextRange.Font.Name = FONT
        text.TextRange.Font.NameFarEast = FONT
        text.TextRange.ParagraphFormat.Alignment = 2
        made[name] = box
    weights = [abs(e[3]) for e in graph.edges if e[3] is not None]
    heavy = max(weights, default=0)
    arrows = directed if isinstance(directed, bool) else kind in ('tree', 'flow')
    styled = {'tree': 2, 'flow': 2, 'sides': 3}.get(kind, 1)
    sideways = kind == 'tree' and graphs.is_sideways(graph, boxes)
    taken = [(x, y, x + w, y + h) for x, y, w, h in boxes.values()]
    for a, b, label, weight in graph.edges:
        out, into, spots = graphs.route(a, b, boxes, kind, sideways)
        line = shapes.AddConnector(styled, 0, 0, 10, 10)
        line.ConnectorFormat.BeginConnect(made[a], out)
        line.ConnectorFormat.EndConnect(made[b], into)
        line.Line.ForeColor.RGB = rgb('#9aa5b1')
        line.Line.Weight = (1 + 3.5 * abs(weight) / heavy if weight is not None and heavy else 1.25) * scale
        if arrows:
            line.Line.EndArrowheadStyle = 2
        line.ZOrder(1)
        word = label or (short(weight) if weight is not None and len(graph.edges) <= (12 if kind == 'sides' else 24)
                         else '')
        if word and len(graph.edges) <= 60:
            half = sum(9 if ord(c) > 0x2E7F else 5.2 for c in word) / 2 + 3
            spot = next((s for s in spots if not any(s[0] - half < r and s[0] + half > l and s[1] - 7 < d
                                                     and s[1] + 7 > u for l, u, r, d in taken)),
                                                     spots[0] if label else None)
            if spot is None:
                continue  # the width of the line still tells the weight
            taken.append((spot[0] - half, spot[1] - 7, spot[0] + half, spot[1] + 7))
            note = shapes.AddTextbox(1, (spot[0] - half) * scale + left, (spot[1] - 7) * scale + top, 2 * half * scale,
                                     14 * scale)
            frame = note.TextFrame2
            frame.WordWrap = False
            frame.MarginLeft = frame.MarginRight = 2
            frame.MarginTop = frame.MarginBottom = 0
            frame.VerticalAnchor = 3
            frame.TextRange.Text = word
            frame.TextRange.Font.Size, frame.TextRange.Font.Fill.ForeColor.RGB = max(6, 8.5 * scale), rgb(SOFT)
            frame.TextRange.ParagraphFormat.Alignment = 2
            note.Fill.ForeColor.RGB = rgb('#ffffff')
            note.Line.Visible = False
    if groups:
        for i, name in enumerate(groups[:8]):
            x = left + sum(24 + 11 * len(g) for g in groups[:i])
            spot = shapes.AddShape(9, x, top - 24, 9, 9)
            spot.Fill.ForeColor.RGB, spot.Line.Visible = rgb(SERIES[i]), False
            word = shapes.AddTextbox(1, x + 10, top - 28, 14 + 11 * len(name), 16)
            word.TextFrame2.WordWrap = False
            word.TextFrame2.MarginLeft = word.TextFrame2.MarginTop = 2
            word.TextFrame2.TextRange.Text = name
            word.TextFrame2.TextRange.Font.Size = 9
            word.Line.Visible = word.Fill.Visible = False
    return len(graph.edges)


ALIASES = {'invoice': 'invoices', 'receipts': 'invoices', 'ocr': 'import', 'scan': 'import', 'reconciliation': 'reconcile', 'match_accounts': 'reconcile', 'fuzzy': 'match', 'similar': 'match', 'names': 'match', 'predict': 'forecast',
           'variance': 'budget', 'plan': 'budget', 'contribution': 'reasons', 'explain': 'reasons', 'drivers': 'reasons', 'anomaly': 'anomalies',
           'outliers': 'anomalies', 'audit': 'anomalies', 'info': 'look', 'inspect': 'look', 'profile': 'look', 'describe': 'look', 'overview': 'look',
           'search': 'find', 'set': 'write', 'fill': 'write', 'add_column': 'column', 'formula': 'column',
           'calculate': 'calc',
           'evaluate': 'calc', 'groupby': 'summary', 'group': 'summary', 'aggregate': 'summary', 'summarize': 'summary',
           'summarise': 'summary', 'pivot_table': 'pivot', 'plot': 'chart', 'graph': 'relation', 'diagram': 'relation',
           'network': 'relation', 'relationship': 'relation', 'analyse': 'analyze', 'analysis': 'analyze',
           'report': 'analyze', 'dashboard': 'analyze', 'dedupe': 'clean', 'merge': 'join', 'lookup': 'join',
           'vlookup': 'join',
           'append': 'combine', 'concat': 'combine', 'highlight': 'format', 'style': 'format', 'load': 'open',
           'save_as': 'save', 'verify': 'check', 'validate': 'check', 'remove': 'delete', 'create': 'new',
           'add_sheet': 'write', 'sql': 'query', 'select': 'query', 'melt': 'unpivot', 'to_rows': 'unpivot', 'to_columns': 'spread',
           'split_by': 'split', 'fill_form': 'form', 'template': 'form'}


def short(number):
    """40.7万 instead of 407,279.95"""
    return (f'{number / 1e8:.2f}亿' if abs(number) >= 1e8 else f'{number / 1e4:.1f}万' if abs(number) >= 1e5
            else show(number))


def any_of(args):
    return str(args.get('match') or args.get('any') or '').lower() in ('any', 'or', 'true', '或', '任一')


def fold_in(name, names):
    key = tables.fold(name)
    return next((i for i, n in enumerate(names) if tables.fold(n) == key), None)


def sort_key(value, kind):
    known = tables.comparable(value, kind)
    return (0, known, []) if is_number(known) else (1, 0, tables.natural_text(show(value)))


def close(a, b):
    """The same number, or both nothing."""
    if blank(a) and (blank(b) or b == 0) or blank(b) and (blank(a) or a == 0):
        return True
    return is_number(a) and is_number(b) and not tables.is_error(a) and abs(a - b) <= 1e-6 * max(1, abs(b))


def conditions_text(args, table):
    return '，'.join(str(tables.condition(c, table.names)) for c in tables._as_list(args.get('where')))


MOST_SHOWN = 40  # lines of a summary in its answer


class Outputs:
    """Files that this session has written. Written again under the same name, the old one goes to the recycle bin
    instead of a "name (2)" beside it, as long as nobody has changed it in between."""

    def __init__(self, bin=None, known=None):
        self.bin, self.known, self.seen, self.ours = bin, known if known is not None else set(), {}, set()

    @staticmethod
    def _stamp(path):
        try:
            state = os.stat(path)
            return state.st_mtime_ns, state.st_size
        except OSError:
            return None

    def goal(self, path):
        path = Path(path)
        if self.bin and path.is_file() and self.seen.get(str(path).lower()) == self._stamp(path):
            try:
                self.bin([path])
            except (OSError, OfficeError):
                pass  # in use, or no recycle bin
        return free_name(path)

    def note(self, path):
        path = Path(path)
        self.known.add(path)
        self.ours.add(str(path).lower())
        self.seen[str(path).lower()] = self._stamp(path)


def free_name(path):
    """The path itself, or the next one with a number: an existing file is never overwritten."""
    path, n = Path(path), 2
    first = path
    while path.exists():
        path, n = first.with_name(f'{first.stem} ({n}){first.suffix}'), n + 1
    return path
