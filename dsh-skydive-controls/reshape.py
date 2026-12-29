"""Excel steps that bring data into another shape: questions over several tables, columns to rows and back, one sheet or file
per department, and the user's own form filled in.

A part of the class Excel in excel.py. Every step here compares its result with the data it came from before it answers.
"""
import math
from pathlib import Path
import re
import shutil

import com
from com import OfficeError
import engine
import excel  # it imports this module too, so its names are only used inside of functions
import reports
import tables
from tables import blank, is_number, show, truthy

_PERCENT = re.compile(r'率|占比|比重|比例|同比|环比|share|ratio|percent|growth|margin', re.I)
_CELL = re.compile(r'\$?([A-Za-z]{1,3})\$?([1-9]\d{0,6})')
_HOLE = re.compile(r'\{\{\s*([^{}]+?)\s*\}\}')
_ENDS = ' \t\u3000_＿:：'
MOST_SHEETS, MOST_FILES, MOST_FORMS = 60, 100, 100


def number_of(word):
    out = 0
    for sign in word.upper():
        out = out * 26 + ord(sign) - 64
    return out


def total_of(rows, col):
    return math.fsum(v for row in rows if (v := tables.to_number(row[col])) is not None)


def file_name(text):
    return re.sub(r'[\\/:*?"<>|\r\n\t]', ' ', str(text)).strip(' .')[:80] or '未命名'


class Reshaping:
    # -- a question over several tables ----------------------------------------------------------------
    def op_query(self, args):
        """One question in SQL over the sheets of the workbook. It only reads; the answer goes to a new sheet."""
        book = self.attach(args.get('book'))
        sql = str(args.get('sql') or args.get('query') or '').strip()
        if not sql:
            raise OfficeError('Give the question: "sql":"SELECT ... FROM 订单 ..."')
        sheets = [str(book.Worksheets(i).Name) for i in range(1, book.Worksheets.Count + 1)]
        given = args.get('tables')
        if isinstance(given, dict):
            wanted = {str(name): spec if isinstance(spec, dict) else {'sheet': spec} for name, spec in given.items()}
        else:
            wanted = {name: {'sheet': name} for name in (given if isinstance(given, list) else sheets)
                      if given or re.search(rf'(?<!\w){re.escape(str(name))}(?!\w)', sql, re.I)}
        if not wanted:
            raise OfficeError('The question names no sheet of this workbook. The sheets are: ' + ', '.join(f'"{n}"' for n in sheets)[:600])
        base, looks, parts = engine.Engine(com.check), {}, []
        for name, spec in wanted.items():
            _, table = self.list_of(spec, book)
            base.add(name, table)
            parts.append(f'"{table.where}" ({len(table.rows):,} rows)')
            for i, column in enumerate(table.columns):
                if column.kind == 'number':
                    looks.setdefault(tables.fold(column.name), self.formats.get(i, ''))
        names, rows, warnings = base.ask(sql)
        self.notes += warnings
        if not rows:
            return f'The answer is empty: no row of {", ".join(parts)} fits. Nothing was created'
        rows, days = engine.back(rows)
        made = self.new_sheet(book, args.get('to') or args.get('new_sheet') or '查询结果')
        formats = []
        for c, name in enumerate(names):
            numbers = [row[c] for row in rows if is_number(row[c])]
            known = looks.get(tables.fold(name), '')
            whole = all(float(v).is_integer() for v in numbers)
            formats.append('yyyy-mm-dd' if c in days else '' if not numbers or any(isinstance(row[c], str) for row in rows)
                           else known if known and known != 'General'
                           else '0.0%' if _PERCENT.search(name) and max(map(abs, numbers)) <= 20
                           else '0' if whole and (excel._CODE.search(name) or re.search(r'年$|月$|year|month|排名|名次|rank', name, re.I))
                           else '#,##0' if whole else '#,##0.00')
        self.write_table(made, names, rows, looks=formats)
        self.source = str(made.Name)
        self.origin(made, f'来源：{"、".join(parts)}\n算法：{sql}')
        shown = [' | '.join(show(v, 'date') if c in days and v is not None
                            else f'{v:.2%}' if '%' in formats[c] and is_number(v) else show(v) for c, v in enumerate(row))
                 for row in rows[:excel.MOST_SHOWN]]
        return (f'{len(rows):,} rows on the new sheet "{made.Name}", from {", ".join(parts)}\n' + ' | '.join(names)[:300] + '\n'
                + '\n'.join(shown)[:2600]
                + (f'\n... {len(rows) - excel.MOST_SHOWN:,} more, get them with {{"op":"read","sheet":"{made.Name}"}}'
                   if len(rows) > excel.MOST_SHOWN else ''))

    # -- columns to rows and back ----------------------------------------------------------------------
    def op_unpivot(self, args):
        """One row per figure instead of one column per month."""
        sheet, table = self.list_of(args)
        value = str(args.get('value') or '数值')
        long, empty = reports.unpivot(table, args.get('columns'), args.get('keep'), args.get('names'), value)
        picked = [i for i, n in enumerate(table.names) if n not in long.names]
        before = math.fsum(total_of(table.rows, i) for i in picked)
        after = total_of(long.rows, len(long.names) - 1)
        if abs(before - after) > 1e-6 * max(1, abs(before)):
            raise OfficeError(f'Nothing was written: the figures add up to {show(before)} before and to {show(after)} after. Name the "columns" that become rows')
        looks = {self.formats.get(i, '') for i in picked}
        kept = {n: self.formats.get(table.names.index(n), '') for n in long.names if n in table.names}
        made = self.new_sheet(sheet.Parent, args.get('to') or args.get('new_sheet') or f'{table.where[:20]}-竖表')
        self.write_table(made, long.names, long.rows, looks=[
            ('yyyy-mm-dd' if c.kind == 'date' else kept.get(c.name, '') if c.kind == 'number' and c.role != 'id' else '')
            for c in long.columns[:-1]] + [next(iter(looks)) if len(looks) == 1 else ''])
        self.origin(made, f'来源：{table.where}!{self.span(table, sheet=False).replace("$", "")}，由横表转成')
        self.source = str(made.Name)
        return (f'{len(table.rows):,} rows with {len(picked)} columns of figures became {len(long.rows):,} rows on the new sheet "{made.Name}": '
                + ' | '.join(long.names) + (f'; {empty} empty cells were left out' if empty else '')
                + f'. Checked: the figures add up to {show(tables.clean_float(after))} before and after')

    def op_spread(self, args):
        """A column whose values become columns: the way back from `unpivot`."""
        sheet, table = self.list_of(args)
        across, value = args.get('cols'), args.get('value') or args.get('values')
        across, value = (v[0] if isinstance(v, list) and v else v for v in (across, value))
        if not across or not value:
            raise OfficeError('Say which column becomes the header and which holds the figures: "rows":["门店"],"cols":"月份","value":"销售额"')
        names, rows, twice = reports.spread(table, args.get('rows'), across, value)
        keys, at = len(tables._as_list(args.get('rows'))) or len(table.names) - 2, table.index(value)
        look = self.formats.get(at, '')
        if table.columns[at].kind == 'number':
            before, after = total_of(table.rows, at), math.fsum(total_of(rows, c) for c in range(keys, len(names)))
            if abs(before - after) > 1e-6 * max(1, abs(before)):
                raise OfficeError(f'Nothing was written: the figures add up to {show(before)} before and to {show(after)} after')
        made = self.new_sheet(sheet.Parent, args.get('to') or args.get('new_sheet') or f'{table.where[:20]}-横表')
        self.write_table(made, names, rows, looks=[
            'yyyy-mm-dd' if table.column(n).kind == 'date' else '' for n in names[:keys]] + [look] * (len(names) - keys))
        self.origin(made, f'来源：{table.where}!{self.span(table, sheet=False).replace("$", "")}，由竖表转成')
        self.source = str(made.Name)
        if twice:
            self.notes.append(f'{twice} cells hold more than one record; numbers were added up, texts written side by side')
        return (f'{len(table.rows):,} rows became {len(rows):,} rows and {len(names)} columns on the new sheet "{made.Name}": '
                + ' | '.join(map(str, names))[:300])

    # -- one part for each department ------------------------------------------------------------------
    def op_split(self, args):
        """A sheet or a file of its own for every value of a column."""
        sheet, table = self.list_of(args)
        book, by = sheet.Parent, args.get('by')
        by = by[0] if isinstance(by, list) and len(by) == 1 else by
        if not by or isinstance(by, list):
            raise OfficeError('Say by which one column to split: "by":"部门"')
        at, into = table.index(by), str(args.get('into') or ('files' if args.get('to') or args.get('name') else 'sheets')).lower()
        if into not in ('sheets', 'files', 'sheet', 'file', '工作表', '文件'):
            raise OfficeError('"into" is "sheets" or "files"')
        cols = [table.index(n) for n in tables._as_list(args.get('columns'))] or list(range(len(table.names)))
        picked = [r for r in tables.select(table, args.get('where'), excel.any_of(args)) if not all(map(blank, table.rows[r]))]
        parts, kind = {}, table.columns[at].kind
        for r in picked:
            value = table.rows[r][at]
            name = tables.EMPTY if blank(value) else show(value, kind) if kind == 'date' else show(value).strip()
            parts.setdefault(tables.fold(name), (name, []))[1].append([table.rows[r][c] for c in cols])
        if not parts:
            raise OfficeError('No row meets the conditions')
        parts = sorted(parts.values(), key=lambda p: tables.natural_text(p[0]))
        files = into in ('files', 'file', '文件')
        if len(parts) > (MOST_FILES if files else MOST_SHEETS):
            raise OfficeError(f'"{by}" has {len(parts)} different values, too many for {"files" if files else "sheets"}')
        if sum(len(rows) for _, rows in parts) != len(picked):
            raise OfficeError('Nothing was written: the parts do not hold all rows')
        names, formats = [table.names[c] for c in cols], self.formats
        looks = [('yyyy-mm-dd' if table.columns[c].kind == 'date' else '' if table.columns[c].role == 'id' else self.look_of(table, table.names[c]))
                 if table.columns[c].kind in ('date', 'number') else '' for c in cols]
        done = []
        if files:
            folder = self.allowed(args.get('to') or f'{table.where}-按{table.names[at]}拆分', writing=True)
            if folder.suffix.lower() in ('.xlsx', '.xls', '.csv'):
                raise OfficeError('"to" is the folder for the files; their names come from "name", like "{部门}-三月"')
            folder.mkdir(parents=True, exist_ok=True)
            pattern, app = str(args.get('name') or '{}'), self.app
            if '{' not in pattern:
                pattern += '-{}'
            home = self.book
            try:
                for name, rows in parts:
                    com.check()
                    path = self.outputs.goal(folder / f'{file_name(re.sub(r"[{][^{}]*[}]", lambda _: name, pattern))}.xlsx')
                    other = app.Workbooks.Add()
                    try:
                        self.app, page = app, other.Worksheets(1)
                        page.Cells.Font.Name, page.Cells.Font.Size = excel.FONT, 10
                        page.Name = re.sub(r"[\[\]:*?/\\']", ' ', name).strip()[:31] or '数据'
                        self.write_table(page, names, rows, looks=looks)
                        other.SaveAs(str(path), 51)
                    finally:
                        other.Close(False)
                    self.outputs.note(path)
                    done.append((path, len(rows)))
            finally:
                self.book = home
                made = [p for p, _ in done]
                if made:
                    self._undo(f'{len(made)} files in {folder}', lambda book: self._bin(made))
            told = f'{len(done)} files in {folder}: ' + ', '.join(f'{p.name} {n:,}' for p, n in done)[:1200]
        else:
            for name, rows in parts:
                com.check()
                made = self.new_sheet(book, name, show_it=False)
                made.Activate()
                self.write_table(made, names, rows, looks=looks)
                done.append((str(made.Name), len(rows)))
            told = f'{len(done)} new sheets: ' + ', '.join(f'"{p}" {n:,}' for p, n in done)[:1200]
            sheet.Activate()
        self.formats, self.source = formats, table.where
        sums = [f'{table.names[c]} {show(tables.clean_float(total_of([table.rows[r] for r in picked], c)))}' for c in cols
                if table.columns[c].role == 'measure'][:3]
        return (told + f'. Checked: together they hold all {len(picked):,} rows' + (f' ({", ".join(sums)})' if sums else ''))

    def _bin(self, paths):
        """To the recycle bin, but only what nobody has changed since."""
        same = [p for p in paths if p.is_file() and self.outputs.seen.get(str(p).lower()) == self.outputs._stamp(p)]
        if self.outputs.bin is None or not same:
            raise OfficeError('These files were changed or are gone; nothing was removed')
        self.outputs.bin(same)

    # -- the user's own form ---------------------------------------------------------------------------
    def op_form(self, args):
        """A copy of a form with the figures beside their words and rows below their headers; its formulas stay."""
        values = args.get('values') or args.get('fields') or {}
        if not isinstance(values, dict):
            raise OfficeError('"values" is {"部门":"市场部","E3":100}: the word on the form, or a cell, and what belongs there')
        path, table, book = args.get('path') or args.get('template'), None, None
        if args.get('from') or not path:
            book = self.attach(args.get('book'))
        if args.get('from'):
            other = args['from']
            _, table = self.list_of(other if isinstance(other, dict) else {'sheet': other}, book)
        elif args.get('rows'):
            rows = args['rows']
            if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
                raise OfficeError('"rows" is [{"日期":"2026-03-01","金额":50}, ...] with the headers of the form')
            names = list(dict.fromkeys(k for r in rows for k in r))
            table = tables.describe(tables.Table(names, [[r.get(n) for n in names] for r in rows], where='rows'))
        picked = [] if table is None else [table.rows[r] for r in tables.select(table, args.get('where'), excel.any_of(args))
                                           if not all(map(blank, table.rows[r]))]
        if not values and not picked:
            raise OfficeError('Say what to fill in: "values":{"部门":"市场部"} and/or "from":"明细"')
        if args.get('each'):
            if table is None:
                raise OfficeError('"each" needs "from": the table with one row per form')
            if len(picked) > MOST_FORMS:
                raise OfficeError(f'{len(picked)} forms are too many at once; narrow it down with "where"')
        target = None
        if path:
            source = self.allowed(path, reading=True)
            if source.suffix.lower() not in ('.xlsx', '.xlsm', '.xls', '.xltx'):
                raise OfficeError(f'{source.name} is no Excel form')
            suffix = '.xlsx' if source.suffix.lower() == '.xltx' else source.suffix
            target = self.allowed(args.get('to') or str(source.with_name(f'{source.stem}-已填{suffix}')), writing=True)
            if target.suffix.lower() != suffix.lower():
                target = target.with_name(target.name + suffix)
            target = self.outputs.goal(target)
            shutil.copy2(source, target)
            self._ready_app()
            home, book = self.book, None
        try:
            if path:
                book = self._open(target)
            form = self.sheet(book, args.get('sheet'))
            if table is not None and str(form.Name) == table.where and not path:
                raise OfficeError('Say which sheet is the form: "sheet":"模板"')
            jobs = ([({**values, **dict(zip(table.names, row))}, [], row) for row in picked] if args.get('each')
                    else [(values, picked, None)])
            # everything is planned on the empty form first, so that a word that is not there changes nothing
            plan = self._plan_form(form, jobs[0][0], table if not args.get('each') else None, len(jobs[0][1]), args)
            told, made = [], []
            for number, (fields, rows, row) in enumerate(jobs, 1):
                com.check()
                page = form
                if not path or len(jobs) > 1:
                    pattern = str(args.get('name') or (not path and not args.get('each') and args.get('to')) or '')
                    name = (re.sub(r'\{+([^{}]*)\}+', lambda f: show(fields.get(f[1].strip(), '')), pattern) if pattern
                            else show(row[0]) if row else f'{form.Name}-已填')
                    page = self._copy_sheet(book, form, name)
                told.append(self._fill_form(page, plan, fields, rows, table))
                made.append(str(page.Name))
            if path:
                if len(jobs) > 1:
                    self.app.DisplayAlerts = False
                    form.Delete()
                book.Worksheets(made[0]).Activate()
                book.Save()
        except BaseException:
            if path:  # only the copy that was made here
                if book is not None:
                    book.Close(False)
                target.unlink(missing_ok=True)
                self.book = home
            raise
        self.source = made[0]
        if path:
            self.outputs.note(target)

            def back(book):
                book.Close(False)
                self._bin([target])
            self._step = [(f'the file {target.name}', back)]
        place = f'the new file {target}' if path else 'the new sheet' + ('s' if len(made) > 1 else '')
        return (f'Filled {len(made)} form{"s" if len(made) > 1 else ""} in {place}: ' + ', '.join(f'"{m}"' for m in made)[:500]
                + '. ' + told[0] + (f'. And so on for {len(made) - 1} more' if len(made) > 1 else ''))

    def _copy_sheet(self, book, form, name):
        form.Copy(None, book.Sheets(book.Sheets.Count))
        page = book.Sheets(book.Sheets.Count)
        name = re.sub(r"[\[\]:*?/\\]", ' ', str(name)).strip().strip("'")[:28] or '已填'
        names = {str(book.Sheets(i).Name).lower() for i in range(1, book.Sheets.Count)}
        final, n = name, 2
        while final.lower() in names:
            final, n = f'{name}{n}', n + 1
        page.Name, page.Visible = final, -1
        self.made.add((self.book, final))
        self._undo(f'the sheet "{final}"', lambda book: self._drop_sheet(book, final))
        return page

    def _plan_form(self, form, fields, table, count, args):
        """Where everything goes: {'fields': {word: [(row, column, text or None)]}, 'rows': ...}. Nothing is written."""
        area = form.UsedRange
        top, left = int(area.Row), int(area.Column)
        grid, formulas = self._values(area), self._values(area, formulas=True)
        high, wide = len(grid), max(map(len, grid))
        merged = self.merged(form, top, left, high, wide)
        owner = {(r, c): m for m in merged for r in range(m[0], m[2] + 1) for c in range(m[1], m[3] + 1)}

        def state(r, c):
            """'free', 'formula' or 'filled'; beside the used part everything is free."""
            if r >= high or c >= wide:
                return 'free'
            r, c = owner.get((r, c), (r, c))[:2]
            return ('formula' if isinstance(formulas[r][c], str) and formulas[r][c].startswith('=')
                    else 'free' if blank(grid[r][c]) or not str(grid[r][c]).strip(_ENDS) else 'filled')
        words = [(r, c, str(v)) for r, line in enumerate(grid) for c, v in enumerate(line)
                 if isinstance(v, str) and v.strip() and not str(formulas[r][c]).startswith('=')]
        over, places, missing, wrong, spare = truthy(args.get('overwrite')), {}, [], [], []
        for word in fields:
            key = tables.fold(str(word))
            if found := _CELL.fullmatch(str(word).strip()):
                r, c = int(found[2]) - top, number_of(found[1]) - left
                if state(r, c) != 'free' and not over:
                    wrong.append(f'{word} is not empty ({state(r, c)})')
                places[word] = [(r + top, c + left, None)]
                continue
            holes = [(r + top, c + left, v) for r, c, v in words if any(tables.fold(h) == key for h in _HOLE.findall(v))]
            if holes:
                places[word] = holes
                continue
            spots = [(r, c, v) for r, c, v in words if tables.fold(v.strip(_ENDS)) == key]
            if not spots:
                missing.append(str(word))
                continue
            if len(spots) > 1:
                wrong.append(f'"{word}" stands {len(spots)} times: ' + ', '.join(excel.address(r + top, c + left) for r, c, _ in spots[:6])
                             + '; name the cell instead')
                continue
            r, c, text = spots[0]
            area = owner.get((r, c), (r, c, r, c))
            if state(r, area[3] + 1) == 'free':
                places[word] = [(r + top, area[3] + 1 + left, None)]
            elif re.search(r'[:：][ \u3000_＿]*$', text):
                places[word] = [(r + top, c + left, text)]
            elif state(area[2] + 1, c) == 'free':
                places[word] = [(area[2] + 1 + top, c + left, None)]
            elif over and state(r, area[3] + 1) == 'filled':
                places[word] = [(r + top, area[3] + 1 + left, None)]
            else:
                wrong.append(f'beside and below "{word}" ({excel.address(r + top, c + left)}) nothing is free; name the cell, or "overwrite":true')
        plan = {'fields': places, 'rows': None}
        if table is not None and count:
            plan['rows'], spare = self._plan_rows(table, count, args, grid, formulas, merged, top, left, state)
        if args.get('each') and missing and places:  # columns of the table that this form does not ask for
            spare, missing = [m for m in missing if m not in (args.get('values') or {})], [m for m in missing if m in (args.get('values') or {})]
        if missing or wrong:
            there = list(dict.fromkeys(v.strip(_ENDS) for _, _, v in words if len(v) <= 20))
            raise OfficeError('Nothing was filled in. ' + '; '.join(([f'Not on the form: {", ".join(missing)}'] if missing else []) + wrong)
                              + f'. The form says: {", ".join(there)[:700]}')
        if spare:
            self.notes.append(f'NOT on the form and so not filled in: {", ".join(spare)}')
        return plan

    def _plan_rows(self, table, count, args, grid, formulas, merged, top, left, state):
        other = args.get('map') if isinstance(args.get('map'), dict) else {}
        wanted = {tables.fold(str(other.get(n, n))): n for n in table.names}
        best, head = {}, None
        for r, line in enumerate(grid):
            found = {wanted[k]: c for c, v in enumerate(line) if isinstance(v, str) and (k := tables.fold(v.strip(_ENDS))) in wanted}
            if len(found) > len(best):
                best, head = found, r
        if head is None or len(best) < min(2, len(table.names)):
            raise OfficeError(f'Nothing was filled in: no row of the form holds the headers {", ".join(table.names)[:300]}. Name them with "map":{{"金额":"报销金额"}}')
        lost = [n for n in table.names if n not in best]
        if bad := [n for n in lost if n in other]:
            raise OfficeError(f'Nothing was filled in: the form has no header {", ".join(str(other[n]) for n in bad)}')
        first = max([m[2] for m in merged if m[0] <= head <= m[2] and any(m[1] <= c <= m[3] for c in best.values())] + [head]) + 1
        room, r = 0, first
        while r < len(grid):
            if any(state(r, c) != 'free' for c in best.values()) or any(
                    isinstance(v, str) and (tables.TOTAL.match(v) or reports._FOOT.match(v)) for v in grid[r]):
                break
            room, r = room + 1, r + 1
        below = r < len(grid)
        insert = max(0, count - room) if below else 0
        if insert and room < 2:
            raise OfficeError('Nothing was filled in: the form needs at least two empty rows below its headers, so that more rows can be added between them')
        if insert and any(m[2] >= first and m[0] < first + room for m in merged):
            raise OfficeError(f'Nothing was filled in: {count} rows do not fit into {room}, and rows with merged cells cannot be added. Make room on the form first')
        # columns with a formula in the first row go on in every row; a running number is counted on
        carry = [c for c, v in enumerate(formulas[first]) if isinstance(v, str) and v.startswith('=')] if room else []
        serial = next((c for c, v in enumerate(grid[head]) if isinstance(v, str) and re.fullmatch(r'\s*(?:序\s*号|编\s*号|No\.?)\s*', v, re.I)
                       and c not in best.values() and c not in carry and (not room or state(first, c) == 'free')), None)
        return {'first': first + top, 'room': room, 'insert': insert, 'left': left, 'columns': {n: c + left for n, c in best.items()},
                'carry': [c + left for c in carry], 'serial': None if serial is None else serial + left}, lost

    def _fill_form(self, page, plan, fields, rows, table):
        put, errors = [], self._errors(page)
        texts = {}
        for word, places in plan['fields'].items():
            value = excel.typed(fields.get(word))
            day = tables.to_date(fields[word]) if isinstance(fields.get(word), str) and re.fullmatch(r'\s*\d{4}\D\d{1,2}\D\d{1,2}日?\s*', fields[word]) else None
            if table is not None and word in table.names and table.column(word).kind == 'date' and is_number(value):
                day = value
            for r, c, text in places:
                cell = page.Cells(r, c)
                if text is None or _HOLE.fullmatch(text.strip()):
                    cell.Formula = value if day is None else day
                    if day is not None and not excel.is_date_format(cell.NumberFormat):
                        cell.NumberFormat = 'yyyy-mm-dd'
                    put.append((r, c, value if day is None else day))
                else:
                    said = show(day, 'date') if day is not None else show(fields.get(word)) if not blank(fields.get(word)) else ''
                    old = texts.get((r, c), text)
                    new = (_HOLE.sub(lambda h: said if tables.fold(h[1]) == tables.fold(str(word)) else h[0], old) if _HOLE.search(old)
                           else old.rstrip(' _＿\u3000') + said)
                    texts[r, c] = new
                    cell.Value2 = excel.plain(new)
        told, spot = [f'{len(plan["fields"])} fields'] if plan['fields'] else [], plan['rows']
        if spot and rows:
            first, count = spot['first'], len(rows)
            if spot['insert']:
                last = first + spot['room'] - 1  # before the last empty row, so that a total below takes the new rows in
                page.Rows(f'{last}:{last + spot["insert"] - 1}').Insert(-4121, 0)
            for c in spot['carry'] if count > 1 else ():
                page.Range(excel.address(first, c, first + count - 1, c)).FillDown()
            sums = {}
            for name, c in spot['columns'].items():
                i = table.index(name)
                kind = table.columns[i].kind
                column = [[tables.to_date(row[i]) if kind == 'date' and isinstance(row[i], str) and tables.to_date(row[i]) is not None else row[i]]
                          for row in rows]
                area = self.put(page, first, c, column)
                if kind == 'date' and not excel.is_date_format(page.Cells(first, c).NumberFormat):
                    area.NumberFormat = 'yyyy-mm-dd'
                put += [(first + n, c, v[0]) for n, v in enumerate(column)]
                if table.columns[i].role == 'measure':
                    sums[c] = name, total_of(rows, i)
            if spot['serial']:
                self.put(page, first, spot['serial'], [[n] for n in range(1, count + 1)])
            told.append(f'{count} rows from row {first}' + (f' ({spot["insert"]} added)' if spot['insert'] else ''))
            self.app.Calculate()
            told += self._totals_below(page, first + max(count, spot['room']), sums)
        self.app.Calculate()
        last = {(r, c): v for r, c, v in put}
        lost = [excel.address(r, c) for (r, c), v in last.items() if len(last) <= 400
                and not (isinstance(v, str) and v.startswith('=')) and not self._same(page.Cells(r, c).Value2, v)]
        if lost:
            raise OfficeError(f'The form did not take these cells as they are: {", ".join(lost[:8])}. It may be protected or merged there')
        if fresh := self._errors(page) - errors:
            told.append(f'FORMULA ERRORS on the form now: {", ".join(sorted(fresh)[:8])}')
        return ', '.join(told)

    @staticmethod
    def _same(there, wanted):
        if isinstance(wanted, str):
            wanted = wanted[1:] if wanted.startswith("'") else wanted
            return show(there).strip() == wanted.strip() or str(there or '').strip() == wanted.strip()
        return excel.close(there, wanted)

    def _errors(self, page):
        values, row, col = self.grid(page)
        return {excel.address(row + r, col + c) for r, line in enumerate(values) for c, v in enumerate(line) if tables.is_error(v)}

    def _totals_below(self, page, row, sums):
        """Compares a total on the form with the sum of the rows that were filled in."""
        out = []
        for c, (name, right) in sums.items():
            for r in range(row, row + 3):
                cell = page.Cells(r, c)
                if isinstance(cell.Formula, str) and re.match(r'=\s*(?:SUM|SUBTOTAL)\(', cell.Formula, re.I):
                    got = cell.Value2
                    out.append(f'{name}: the total on the form is {show(right)}, as it should be' if excel.close(got, right)
                               else f'WRONG TOTAL on the form in {excel.address(r, c)}: {show(got)}, but the rows add up to {show(right)}. Its formula is {cell.Formula}')
                    break
        return out
