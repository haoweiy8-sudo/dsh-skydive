"""A small database in memory for questions that need more than one summary: several tables, ranks in groups, running sums.

SQLite, which comes with Python. A question can only read: no file, no other database and no change of the data.
Numbers are kept as decimals and days as texts like 2026-03-31, so that a division never loses its fraction and a day can be
compared the way it is written.
"""
from collections import Counter
import re
import sqlite3
import statistics
import time

import tables
from tables import DataError, blank, is_number

LIMIT = 60.0  # seconds for one question
MOST_ROWS = 1_000_000  # what a sheet of Excel can hold, about
PROVE = 300_000  # rows up to which an answer is worked out a second time from the rows in reverse order
_PARTS = re.compile(r"""('(?:[^']|'')*'|"(?:[^"]|"")*"|`[^`]*`|\[[^\]]*\]|--[^\n]*|/\*.*?\*/)""", re.S)
_DAY = re.compile(r'\d{4}-\d{2}-\d{2}(?: \d{2}:\d{2}(?::\d{2})?)?')
_CODES = re.compile(r'\s*0\d')


def day_text(number):
    when = tables.moment(number)
    return when.strftime('%Y-%m-%d') + (when.strftime(' %H:%M:%S') if when.hour or when.minute or when.second else '')


def stored(values, column):
    """The values of a column as the database keeps them, and how many do not fit the kind of the column."""
    if column.kind == 'number' and column.role != 'id':
        out = [None if v is None or v == '' else float(v) if type(v) in (int, float) else tables.to_number(v) for v in values]
        odd = [i for i, (v, n) in enumerate(zip(values, out)) if n is None and not blank(v) and not tables.is_error(v)]
        return [None if v is None or tables.is_error(raw) else float(v) for raw, v in zip(values, out)], len(odd)
    if column.kind == 'date':
        out, odd = [], 0
        for v in values:
            number = None if blank(v) else tables.comparable(v, 'date')
            odd += number is None and not blank(v)
            out.append(None if number is None or not 0 < number < 2958466 else day_text(number))
        return out, odd
    return [None if blank(v) or tables.is_error(v) else v.strip() if isinstance(v, str)
            else tables.clean_float(v) if is_number(v) else str(v) for v in values], 0


class _Median:
    how = staticmethod(statistics.median)

    def __init__(self):
        self.values = []

    def step(self, value):
        if is_number(value):
            self.values.append(value)

    def finalize(self):
        return self.how(self.values) if self.values else None


class _Deviation(_Median):
    how = staticmethod(lambda v: statistics.stdev(v) if len(v) > 1 else 0.0)


def _part(pick):
    def of(text):
        try:
            return pick(int(str(text)[:4]), int(str(text)[5:7]), str(text)[:10]) if text is not None else None
        except ValueError:
            return None
    return of


def readable(action, first, second, *rest):
    """Only reading and calculating is allowed."""
    if action == sqlite3.SQLITE_FUNCTION and str(second).lower() in ('load_extension', 'readfile', 'writefile', 'edit'):
        return sqlite3.SQLITE_DENY
    return (sqlite3.SQLITE_OK if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION,
                                            sqlite3.SQLITE_RECURSIVE) else sqlite3.SQLITE_DENY)


def exact(sql):
    """3/2 is 1 in SQL and 1.5 for everybody else, so every division is made one of decimals. Comments go."""
    parts = _PARTS.split(str(sql).strip().rstrip(';；').strip())
    for i, part in enumerate(parts):
        if i % 2 == 0:
            part = part.translate(str.maketrans('，（）；＝＞＜＊＋／', ',();=><*+/'))
            parts[i] = part.replace('/', '*1.0/')
        elif part.startswith(('--', '/*')):
            parts[i] = ' '
    return ''.join(parts)


class Engine:
    def __init__(self, check=lambda: None, limit=LIMIT):
        self.check, self.limit, self.until, self.why = check, limit, 0, None
        self.tables, self.odd = {}, []

    def add(self, name, table):
        self.tables[name] = table

    def _open(self, backwards=False):
        base = sqlite3.connect(':memory:', check_same_thread=False)
        # else a misspelt "column" would be taken for a text without a word
        base.setconfig(sqlite3.SQLITE_DBCONFIG_DQS_DML, False)
        base.setconfig(sqlite3.SQLITE_DBCONFIG_DQS_DDL, False)
        for made, names in ((_Median, ('median', '中位数')), (_Deviation, ('stdev', 'stddev', 'std'))):
            for name in names:
                base.create_aggregate(name, 1, made)
        for name, pick in (('year', lambda y, m, d: y), ('month', lambda y, m, d: m), ('quarter', lambda y, m, d: (m + 2) // 3),
                           ('ym', lambda y, m, d: f'{y}-{m:02}'), ('yq', lambda y, m, d: f'{y}Q{(m + 2) // 3}'),
                           ('day', lambda y, m, d: int(d[8:10]))):
            base.create_function(name, 1, _part(pick), deterministic=True)
        for name, table in self.tables.items():
            columns, wrong = [], []
            for i, column in enumerate(table.columns):
                self.check()
                values, odd = stored([row[i] for row in table.rows], column)
                columns.append(values)
                if odd:
                    wrong.append(f'{odd} values in "{column.name}" of "{name}" are no {column.kind} and count as empty')
            if not backwards:
                self.odd += wrong
            quoted = '"' + name.replace('"', '""') + '"'
            names = ', '.join('"' + str(n).replace('"', '""') + '"' for n in table.names)
            base.execute(f'CREATE TABLE {quoted} ({names})')
            rows = (r for r in zip(*(reversed(c) if backwards else c for c in columns)) if any(v is not None for v in r))
            base.executemany(f'INSERT INTO {quoted} VALUES ({", ".join("?" * len(table.names))})', rows)
        base.commit()
        base.set_authorizer(readable)
        base.set_progress_handler(self._watch, 20_000)
        return base

    def _watch(self):
        try:
            self.check()
        except BaseException as error:  # the user has stopped the task; it is raised again outside of the database
            self.why = error
            return 1
        return time.monotonic() > self.until

    def _ask(self, sql, backwards=False):
        base = None
        try:
            base = self._open(backwards)
            self.until, self.why = time.monotonic() + self.limit, None
            found = base.execute(sql)
            if found.description is None:
                raise DataError('Only a question that begins with SELECT or WITH is possible')
            rows = found.fetchmany(MOST_ROWS + 1)
            if len(rows) > MOST_ROWS:
                raise DataError(f'That gives more than {MOST_ROWS:,} rows. Are the tables tied together by a common column?')
            return [d[0] for d in found.description], [list(r) for r in rows]
        except (sqlite3.Error, sqlite3.Warning) as error:
            if self.why is not None:
                raise self.why
            told = str(error)
            if 'interrupted' in told:
                raise DataError(f'No answer within {self.limit:.0f} seconds. Tie the tables together by a common column, or ask for less') from None
            if 'not authorized' in told or 'prohibited' in told or 'one statement' in told:
                raise DataError('Only one question that begins with SELECT or WITH is possible; it cannot change anything') from None
            raise DataError(f'The question was not understood: {told}. There are ' + self.described()) from None
        finally:
            if base is not None:
                base.close()

    def described(self):
        return '; '.join(f'"{name}" with ' + ', '.join(f'"{n}"' for n in table.names)[:500]
                         for name, table in self.tables.items())[:1500]

    def ask(self, sql):
        """(names, rows, warnings). The answer is worked out twice, the second time from the rows in reverse order: when
        that changes it, the question leaves something open and the first answer would be one of several."""
        if not str(sql or '').strip():
            raise DataError('Give the question: "sql":"SELECT ... FROM \\"sheet\\" ..."')
        self.odd = []
        text = exact(sql)
        names, rows = self._ask(text)
        warnings = list(self.odd)
        if sum(len(t.rows) for t in self.tables.values()) <= PROVE and len(rows) <= PROVE:
            again = self._ask(text, backwards=True)[1]
            if Counter(map(_mark, rows)) != Counter(map(_mark, again)):
                warnings.insert(0, 'NOT CERTAIN: this answer changes with the order of the rows. Either a column stands beside SUM, COUNT and so on '
                                   'without being in GROUP BY, or ties are cut off by LIMIT or ROW_NUMBER (use RANK, or name one more column in '
                                   'ORDER BY). Correct the question before you use these figures')
        seen, unique = Counter(), []
        for name in names:
            name = re.sub(r'\s+', ' ', str(name).replace('*1.0/', '/')).strip()[:60] or '列'
            seen[name] += 1
            unique.append(name if seen[name] == 1 else f'{name}_{seen[name]}')
        return unique, rows, warnings


def _mark(row):
    return tuple(float(f'{v:.9g}') if isinstance(v, float) else v for v in row)


def back(rows):
    """(rows for a sheet, numbers of the columns that hold days): texts like 2026-03-31 become days again."""
    days = set()
    for c in range(len(rows[0]) if rows else 0):
        there = [row[c] for row in rows if row[c] is not None]
        if there and all(isinstance(v, str) and _DAY.fullmatch(v) for v in there):
            days.add(c)
    return [[tables.to_date(v) if c in days and v is not None else tables.clean_float(v) for c, v in enumerate(row)]
            for row in rows], days
