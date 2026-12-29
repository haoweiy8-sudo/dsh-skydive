"""Excel steps for the books: which entries of two accounts belong together, names that mean the same, plan against actual,
what made a figure change, what comes next, and which rows look wrong.

A part of the class Excel in excel.py. The calculations are in matching.py and planning.py; here they get their data and
their sheets. Whatever is only likely is marked as such on the sheet and told with the answer.
"""
from collections import Counter
from dataclasses import replace
from datetime import datetime
import math
import re

import com
from com import OfficeError
import excel  # it imports this module too, so its names are only used inside of functions
import matching
from matching import AGREED, DIFFERENT, DOUBT, ONLY_LEFT, ONLY_RIGHT
import planning
import reports
import tables
from tables import blank, is_number, show, to_number, truthy

_AMOUNT = re.compile(r'金额|发生额|价税合计|总额|实收|实付|amount|total', re.I)
_IN = re.compile(r'^(?:收入|贷方|存入|转入|进账|收款)(?:金额|发生额)?$|^credit', re.I)
_OUT = re.compile(r'^(?:支出|借方|取出|转出|付款)(?:金额|发生额)?$|^debit', re.I)
_PARTY = re.compile(r'对方|户名|客户|供应商|往来|单位|公司|商户|收款人|付款人|姓名|名称|customer|supplier|vendor|payee|name', re.I)
_NUMBER = re.compile(r'流水号|单号|票号|发票号码|凭证号|订单号|编号|号码$|\bno\.?$|\bid$|number', re.I)


def cents(value):
    return int(round(value * 100 + (1e-6 if value >= 0 else -1e-6)))


def money(number):
    return f'{number / 100:,.2f}'


def key_text(value):
    """A reference number as text, however it is stored: 1001, "1001 " and "'1001" are one."""
    if blank(value):
        return ''
    if is_number(value) and float(value).is_integer():
        return str(int(value))
    return tables.fold(str(value).strip().lstrip("'"))


def line_of(table, row):
    return table.places[row] if table.places else table.top + 1 + row


class Accounting:
    def _other(self, args, book):
        """The second table of a step: a sheet, or {"book":...,"sheet":...}."""
        other = args.get('with') or args.get('right') or args.get('other')
        if not other:
            raise OfficeError('Say what to compare with: "with":"账簿" (a sheet, or {"book":"name","sheet":"..."})')
        if isinstance(other, dict) and other.get('book'):
            _, table = self.list_of({k: v for k, v in other.items() if k in ('sheet', 'range', 'table')}, self.attach(other['book']))
            return table, self.attach(args.get('book') or book)
        return self.list_of(other if isinstance(other, dict) else {'sheet': other}, book)[1], book

    @staticmethod
    def _by_name(table, pattern, kind=None, role=None):
        return next((c.name for c in table.columns if pattern.search(str(c.name)) and (kind is None or c.kind == kind)
                     and (role is None or c.role == role)), None)

    def _party(self, table, given):
        if given is not None:
            return table.names[table.index(given)] if given else None
        found = [c for c in table.columns if c.kind == 'text' and _PARTY.search(str(c.name)) and not _NUMBER.search(str(c.name))]
        return found[0].name if found else None

    # -- two accounts ----------------------------------------------------------------------------------
    def _money_columns(self, table, given):
        """[(column, sign)]: one column with signs, or one for money in and one for money out."""
        listed = tables._as_list(given)
        if not listed:
            come = next((c.name for c in table.columns if _IN.search(str(c.name))), None)
            gone = next((c.name for c in table.columns if _OUT.search(str(c.name))), None)
            listed = [come, gone] if come and gone else [n] if (n := self._by_name(table, _AMOUNT, 'number')) else []
        if not listed:
            sums = [c.name for c in tables.measures(table)]
            if len(sums) != 1:
                raise OfficeError(f'Say which column of "{table.where}" holds the amounts: "amount":"金额", or two of them, in and out: "amount":["收入","支出"]. The columns are: '
                                  + ', '.join(map(str, table.names))[:400])
            listed = sums
        if len(listed) > 2:
            raise OfficeError('"amount" is one column, or two: money in and money out')
        return [(table.names[table.index(n)], 1 if i == 0 else -1) for i, n in enumerate(listed)]

    def _entries(self, table, amounts, day, name, key):
        at = [(table.index(n), sign) for n, sign in amounts]
        day, name, key = (None if n is None else table.index(n) for n in (day, name, key))
        out, empty, fine = [], [], False
        for r, row in enumerate(table.rows):
            there = [(to_number(row[c]), sign) for c, sign in at if not blank(row[c])]
            if not there or any(v is None for v, _ in there):
                if not all(map(blank, row)):
                    empty.append(line_of(table, r))
                continue
            value = math.fsum(v * sign for v, sign in there)
            fine |= abs(value * 100 - round(value * 100)) > 1e-4
            out.append(matching.Entry(r, cents(value), None if day is None or blank(row[day]) else tables.comparable(row[day], 'date'),
                                      '' if name is None or blank(row[name]) else show(row[name]), '' if key is None else key_text(row[key])))
        if empty:
            self.notes.append(f'{len(empty)} rows of "{table.where}" have no amount that can be read and were left out: rows {", ".join(map(str, empty[:12]))}')
        if fine:
            self.notes.append(f'Amounts of "{table.where}" with more than two decimals were rounded to cents')
        if not out:
            raise OfficeError(f'"{table.where}" has no amounts in {", ".join(n for n, _ in amounts)}')
        return out

    def _common_key(self, left, right):
        """Two columns with the same reference numbers, when nobody named them."""
        best = None
        for a in left.columns:
            if not _NUMBER.search(str(a.name)):
                continue
            mine = {key_text(v) for v in left.values(a.name)} - {''}
            for b in right.columns:
                if not _NUMBER.search(str(b.name)) or len(mine) < 3:
                    continue
                theirs = {key_text(v) for v in right.values(b.name)} - {''}
                share = len(mine & theirs) / max(1, min(len(mine), len(theirs)))
                if share >= .5 and (best is None or share > best[0]):
                    best = share, a.name, b.name
        return best[1:] if best else (None, None)

    def op_reconcile(self, args):
        """Which entries of two accounts belong together: by number, by amount and date, and one against several."""
        book = self.attach(args.get('book'))
        right, book = self._other(args, book)
        _, left = self.list_of({**args, 'sheet': args.get('sheet') or self.source}, book)
        if left.where == right.where and left.rows == right.rows:
            raise OfficeError('Both sides are the same table. Name the first one with "sheet" and the second one with "with"')
        if args.get('on'):
            keys = left.names[left.index(args['on'])], right.names[right.index(args.get('right_on') or args['on'])]
        else:
            keys = self._common_key(left, right) if args.get('on') is None else (None, None)
        sides = []
        for table, side, key in ((left, '', keys[0]), (right, 'right_', keys[1])):
            wanted = (args.get('amount') if not side else args.get('right_amount'))
            if side and wanted is None and args.get('amount') is not None:
                try:
                    [table.index(n) for n in tables._as_list(args['amount'])]
                    wanted = args['amount']
                except tables.DataError:
                    pass
            given = args.get('date') if not side else args.get('right_date')
            day = table.names[table.index(given)] if given else next((c.name for c in table.columns if c.kind == 'date'), None)
            party = self._party(table, args.get('name') if not side else args.get('right_name'))
            amounts = self._money_columns(table, wanted)
            sides.append((table, amounts, day, party, key, self._entries(table, amounts, day, party, key)))
        (_, a_cols, a_day, a_name, _, a), (_, b_cols, b_day, b_name, _, b) = sides
        turned = matching.opposite(a, b)
        if turned:
            b = [replace(e, cents=-e.cents) for e in b]
        within = cents(to_number(args.get('within')) or 0)
        days = to_number(args.get('days'))
        days = 3 if days is None else max(0, int(days))
        groups = matching.Reconciler(a, b, days, within, args.get('many', True) is not False, com.check).run()
        for side, entries in ((0, a), (1, b)):  # every entry stands in exactly one group
            seen = sorted(i for g in groups for i in (g.left, g.right)[side])
            if seen != list(range(len(entries))):
                raise OfficeError('Nothing was written: the groups do not hold every entry exactly once')
        order = {DIFFERENT: 0, DOUBT: 1, ONLY_LEFT: 2, ONLY_RIGHT: 3, AGREED: 4}
        groups.sort(key=lambda g: (order[g.state], *(a[i].row for i in g.left[:1]), *(b[i].row for i in g.right[:1])))
        l, r = (left.where, right.where) if left.where != right.where else ('左表', '右表')
        states = {ONLY_LEFT: f'只在{l}', ONLY_RIGHT: f'只在{r}'}
        parts = [[t, *([d] if d else []), *([n] if n else []), *([k] if k else [])]
                 for t, d, n, k in (('行号', a_day and '日期', a_name and '名称', keys[0] and '编号'), ('行号', b_day and '日期', b_name and '名称', keys[1] and '编号'))]
        names = (['组', '结果', '依据'] + [f'{l}·{p}' for p in parts[0]] + [f'{l}·金额'] + [f'{r}·{p}' for p in parts[1]] + [f'{r}·金额'] + ['差额', '说明'])
        rows = []

        def cells(table, entry, part):
            if entry is None:
                return [None] * (len(part) + 1)
            values = {'行号': line_of(table, entry.row), '日期': entry.day, '名称': entry.name, '编号': entry.key}
            return [values[p] or None for p in part] + [entry.cents / 100]
        for n, g in enumerate(groups, 1):
            for i in range(max(len(g.left), len(g.right))):
                rows.append([n, states.get(g.state, g.state), g.how or None]
                            + cells(left, a[g.left[i]] if i < len(g.left) else None, parts[0])
                            + cells(right, b[g.right[i]] if i < len(g.right) else None, parts[1])
                            + [g.difference(a, b) / 100 if i == 0 else None, '；'.join(g.why) if i == 0 else None])
        looks = ['0' if n.endswith('行号') or n == '组' else 'yyyy-mm-dd' if n.endswith('日期') else '#,##0.00' if n.endswith('金额') or n == '差额' else ''
                 for n in names]
        wanted = str(args.get('to') or args.get('new_sheet') or '对账结果')
        made = self.new_sheet(book, wanted)
        self.write_table(made, names, rows, looks=looks)
        self.origin(made, f'{l}（{", ".join(n for n, _ in a_cols)}）对 {r}（{", ".join(n for n, _ in b_cols)}）；日期相差不超过 {days} 天，金额相差不超过 {money(within)}')
        self._paint_states(made, len(rows), len(names), states)
        self._balance_sheet(book, made, names, rows, [states.get(s, s) for s in (AGREED, DIFFERENT, DOUBT, ONLY_LEFT, ONLY_RIGHT)], l, r, wanted)
        self.source = left.where
        return self._told_accounts(groups, a, b, l, r, made, turned, keys, days)

    def _paint_states(self, sheet, count, wide, states):
        """A quiet colour for what somebody has to look at."""
        area = sheet.Range(excel.address(2, 1, count + 1, wide))
        for words, colour in ((DIFFERENT, '#fde2e0'), (DOUBT, '#fff1cc'), (states[ONLY_LEFT], '#eef1f5'), (states[ONLY_RIGHT], '#eef1f5')):
            rule = area.FormatConditions.Add(2, 0, f'=$B2="{words}"')
            rule.Interior.Color = com.rgb(colour)

    def _balance_sheet(self, book, detail, names, rows, states, l, r, wanted):
        """How the two totals lead over to each other, as formulas on the detail."""
        made = self.new_sheet(book, f'{wanted[:24]}-汇总', show_it=False)
        there, last = excel.quoted(str(detail.Name)), len(rows) + 1
        col = {n: excel.letters(names.index(n) + 1) for n in ('结果', f'{l}·金额', f'{r}·金额', '差额')}

        def area(name):
            return f'{there}${col[name]}$2:${col[name]}${last}'
        out = [['结果', f'{l}笔数', f'{l}金额', f'{r}笔数', f'{r}金额', '差额']]
        for n, state in enumerate(states, 2):
            out.append([state] + [text for side in (f'{l}·金额', f'{r}·金额') for text in
                                  (f'=COUNTIFS({area("结果")},$A{n},{area(side)},"<>")', f'=SUMIFS({area(side)},{area("结果")},$A{n})')] + [f'=C{n}-E{n}'])
        end = len(states) + 1
        out.append(['合计', *[f'=SUM({c}2:{c}{end})' for c in 'BCDEF']])
        self.put(made, 1, 1, out, live=True)
        self.dress(made, 1, 1, len(out), 6, ['', '#,##0', '#,##0.00', '#,##0', '#,##0.00', '#,##0.00'], total=True)
        self.freeze(made, 1)
        detail.Activate()

    def _told_accounts(self, groups, a, b, l, r, made, turned, keys, days):
        by = {s: [g for g in groups if g.state == s] for s in matching.STATES}

        def total(entries, listed, side):
            return sum(entries[i].cents for g in listed for i in (g.left, g.right)[side])

        def count(listed, side):
            return sum(len((g.left, g.right)[side]) for g in listed)
        whole = sum(e.cents for e in a), sum(e.cents for e in b)
        out = [f'"{l}" ({len(a):,} entries, {money(whole[0])}) against "{r}" ({len(b):,} entries, {money(whole[1])}), difference {money(whole[0] - whole[1])}. On the new sheet "{made.Name}", the balance on the sheet beside it:',
               f'- {AGREED}: {count(by[AGREED], 0):,} against {count(by[AGREED], 1):,} entries, {money(total(a, by[AGREED], 0))}'
               + (f' (of these {n} where one stands for several)' if (n := sum(len(g.left) + len(g.right) > 2 for g in by[AGREED])) else '')]
        for state, words in ((DIFFERENT, 'same number, another amount'), (DOUBT, 'only likely, the user must decide'), (ONLY_LEFT, f'only in "{l}"'), (ONLY_RIGHT, f'only in "{r}"')):
            listed = by[state]
            if not listed:
                continue
            sums = ' / '.join(money(total(e, listed, side)) for side, e in ((0, a), (1, b)) if count(listed, side))
            shown = []
            for g in listed[:5]:
                e = (a[g.left[0]] if g.left else b[g.right[0]])
                shown.append(' '.join(filter(None, [show(e.day, 'date') if e.day else '', e.name[:16], e.key, money(e.cents),
                                                    f'(difference {money(g.difference(a, b))})' if state == DIFFERENT else '', '；'.join(g.why)[:60]])))
            out.append(f'- {state if state in (DIFFERENT, DOUBT) else words}: {len(listed)} ({words if state in (DIFFERENT, DOUBT) else sums}{", " + sums if state in (DIFFERENT, DOUBT) else ""}): '
                       + '; '.join(shown) + (' …' if len(listed) > 5 else ''))
        if turned:
            self.notes.append(f'"{r}" books with the opposite sign, so its amounts were turned round')
        if keys[0]:
            self.notes.append(f'Matched first by the numbers in {keys[0]} / {keys[1]}, then by amount and at most {days} days apart')
        return '\n'.join(out)

    # -- names that mean the same ----------------------------------------------------------------------
    def _same_names(self, left, right, args):
        """The second table with its names spelled as in the first one, as far as that is certain."""
        mine = left.names[left.index(args.get('on'))] if args.get('on') else self._party(left, None)
        other = right.names[right.index(args.get('right_on') or mine)] if mine else None
        if not mine or not other:
            raise OfficeError('Say which columns hold the names: "on":"客户","right_on":"客户名称"')
        at, rows, sure, doubt = right.index(other), list(right.rows), [], []
        first = {}
        for row in right.rows:
            first.setdefault(str(row[at]), row)
        there = {tables.fold(str(v)) for v in right.values(other)}
        for text, partner, _, verdict, why in matching.pairs(left.values(mine), right.values(other)):
            if verdict in ('相同', '同一家') and tables.fold(text) not in there:
                rows.append([text if i == at else v for i, v in enumerate(first[partner])])
                sure.append(f'{text} = {partner}')
            elif verdict == '请核对':
                doubt.append(f'{text} ? {partner}（{why}）')
        if sure:
            self.notes.append(f'{len(sure)} names were spelled differently and taken as the same: ' + '; '.join(sure[:8]) + (' …' if len(sure) > 8 else ''))
        if doubt:
            self.notes.append(f'NOT joined, only similar, ask the user: ' + '; '.join(doubt[:8]) + (f' and {len(doubt) - 8} more' if len(doubt) > 8 else ''))
        return replace(right, rows=rows)

    def op_match(self, args):
        """Names that mean the same: in two tables, or in one column."""
        book = self.attach(args.get('book'))
        if not (args.get('with') or args.get('right') or args.get('other')):
            return self._name_families(args, book)
        right, book = self._other(args, book)
        _, left = self.list_of({**args, 'sheet': args.get('sheet') or self.source}, book)
        mine = left.names[left.index(args['on'])] if args.get('on') else self._party(left, None)
        if not mine:
            raise OfficeError('Say which column holds the names: "on":"客户"')
        other = right.names[right.index(args.get('right_on') or (mine if tables.fold(mine) in map(tables.fold, right.names) else self._party(right, None) or mine))]
        count = Counter(str(v) for v in left.values(mine) if not blank(v))
        found = matching.pairs(left.values(mine), right.values(other))
        used = {p for _, p, _, verdict, _ in found if verdict in ('相同', '同一家')}
        order = {'请核对': 0, '没有找到': 1, '同一家': 2, '相同': 3}
        rows = [[a, count[a], b or None, score, verdict, why or None] for a, b, score, verdict, why in sorted(found, key=lambda f: (order[f[3]], -(f[2] or 0)))]
        rest = [n for n in dict.fromkeys(str(v) for v in right.values(other) if not blank(v)) if n not in used]
        made = self.new_sheet(book, args.get('to') or args.get('new_sheet') or '名称对照')
        self.write_table(made, [f'{left.where}·{mine}', '次数', f'{right.where}·{other}', '相似度', '判断', '说明'], rows, looks=['', '#,##0', '', '0%', '', ''])
        self.source = left.where
        kinds = Counter(f[3] for f in found)
        doubt = [f'{a} ? {b}（{why}）' for a, b, _, verdict, why in found if verdict == '请核对']
        lost = [a for a, _, _, verdict, _ in found if verdict == '没有找到']
        return (f'{len(found)} names of "{left.where}" against "{right.where}", on the new sheet "{made.Name}": {kinds["相同"]} the same, {kinds["同一家"]} the same in another spelling, '
                f'{kinds["请核对"]} only similar, {kinds["没有找到"]} without a partner; {len(rest)} names only in "{right.where}"'
                + (f'\nOnly similar, the user must decide: {"; ".join(doubt[:10])}{" …" if len(doubt) > 10 else ""}' if doubt else '')
                + (f'\nWithout a partner: {", ".join(lost[:12])}{" …" if len(lost) > 12 else ""}' if lost else '')
                + f'\nTo bring columns over: {{"op":"join","with":"{right.where}","on":"{mine}","right_on":"{other}","fuzzy":true}} joins the certain ones')

    def _name_families(self, args, book):
        _, table = self.list_of(args, book)
        name = table.names[table.index(args['on'])] if args.get('on') else self._party(table, None)
        if not name:
            raise OfficeError('Say which column holds the names: "on":"客户"')
        found = matching.families(table.values(name))
        if not found:
            return f'No two of the {len({str(v) for v in table.values(name)}):,} names in {name} are similar. Nothing was created'
        rows, best = [], {}
        for n, (members, verdict, why) in enumerate(found, 1):
            first = members[0][0]
            for i, (text, count) in enumerate(members):
                rows.append([n, text, count, first, verdict, why if not i else None])
                if verdict == '同一家':
                    best[text] = first
        made = self.new_sheet(book, args.get('to') or args.get('new_sheet') or '相近名称')
        self.write_table(made, ['组', name, '次数', '建议统一为', '判断', '说明'], rows, looks=['0', '', '#,##0', '', '', ''])
        told = ''
        if truthy(args.get('apply')) and any(k != v for k, v in best.items()):
            at = table.index(name)
            tidy = [[*[best.get(str(v).strip(), v) if i == at and not blank(v) else v for i, v in enumerate(row)], row[at]] for row in table.rows]
            copy = self.new_sheet(book, f'{table.where[:20]}-统一名称')
            self.write_table(copy, [*table.names, f'{name}（原来）'], tidy, table)
            self.source = str(copy.Name)
            changed = sum(str(new[at]) != str(new[-1]) for new in tidy)
            told = f' A copy with {changed:,} names made the same is on "{copy.Name}"; only the certain ones were changed, the next steps use this sheet'
        else:
            self.source = table.where
        self.unsure = [({tables.fold(t) for t, _ in members}, why) for members, verdict, why in found if verdict != '同一家']
        shown = [f'{verdict}: ' + ' = '.join(f'{t} ({c})' for t, c in members[:4]) + (f'（{why}）' if verdict != '同一家' else '') for members, verdict, why in found[:12]]
        return (f'{len(found)} groups of names in {name} that may mean the same, on the new sheet "{made.Name}".{told}\n' + '\n'.join(shown)
                + (f'\n... {len(found) - 12} more groups' if len(found) > 12 else '')
                + ('\nThe groups with 请核对 are NOT certain: do not put them together yourself, name them to the user in your answer' if self.unsure else '')
                + ('' if told or not best else f'\nTo make the certain ones the same in a copy: {{"op":"match","on":"{name}","apply":true}}; do not replace them one by one'))

    # -- plan against actual ---------------------------------------------------------------------------
    @staticmethod
    def _canon(sides):
        """Labels of two tables in a form in which 2026-03, 2026年3月 and 3月 are the same."""
        when = [[reports.period(re.sub(r'^(\d{4})-(\d{2})$', r'\1年\2月', str(l))) for l in side] for side in sides]
        if not all(all(w) and w for w in when):
            return [{l: tables.fold(show(l)) for l in side} for side in sides]
        years = [{w[0] for w in side} for side in when]
        bare = any(None in y for y in years) and all(len(y) == 1 for y in years)
        return [{l: (None if bare else w[0], w[1], w[2]) for l, w in zip(side, got)} for side, got in zip(sides, when)]

    def op_budget(self, args):
        """Plan and actual side by side: difference, how much of it is reached, and what is out of line."""
        book = self.attach(args.get('book'))
        two = args.get('with') or args.get('right') or args.get('other')
        limit = to_number(args.get('limit'))
        limit = .1 if limit is None else limit / 100 if limit > 1 else limit
        if two:
            plan, book = self._other(args, book)
        _, table = self.list_of({**args, 'sheet': args.get('sheet') or self.source}, book)
        rows = tables._as_list(args.get('rows') or args.get('by'))
        if two:
            actual = args.get('actual') or self._one_measure(table, 'actual')
            planned = args.get('plan') or (actual if tables.fold(str(actual)) in map(tables.fold, map(str, plan.names)) else self._one_measure(plan, 'plan'))
        else:
            plan = table
            planned = args.get('plan') or self._by_name(table, re.compile(r'预算|计划|目标|plan|budget|target', re.I), 'number')
            actual = args.get('actual') or self._by_name(table, re.compile(r'实际|完成|发生|actual', re.I), 'number')
            if not planned or not actual:
                raise OfficeError('Say which columns: "plan":"预算","actual":"实际", or name a second table: "with":"预算表"')
        if not rows:
            rows = [c.name for c in table.columns if c.kind == 'text' and c.role != 'id'
                    and (not two or tables.fold(c.name) in map(tables.fold, plan.names))][:1]
        if not rows:
            raise OfficeError('Say by what to compare: "rows":["部门"]')
        got = []
        for t, value, where in ((plan, planned, None if two else args.get('where')), (table, actual, args.get('where'))):
            if two and t is plan and args.get('where'):
                try:
                    where = args['where']
                    tables.select(t, where, excel.any_of(args))
                except tables.DataError:
                    where = None
                    self.notes.append(f'"where" was not used on "{t.where}", because it lacks that column')
            s = tables.summarize(t, rows, [{'col': value, 'how': 'sum'}], where=where, any_of=excel.any_of(args), sort='key')
            got.append({tuple(s.label(g)): s.cells[g, None, 0] for g in s.groups})
            titles = [k.title for k in s.keys]
        canon = [self._canon([[k[i] for k in side] for side in got]) for i in range(len(rows))]
        merged, shown = [{}, {}], {}
        for side in (0, 1):
            for label, value in got[side].items():
                key = tuple(canon[i][side][label[i]] for i in range(len(rows)))
                merged[side][key] = merged[side].get(key, 0) + (value or 0)
                shown[key] = label if side or key not in shown else shown[key]
        keys = sorted(shown, key=lambda k: (-abs(merged[1].get(k, 0) - merged[0].get(k, 0)), str(k))) if len(rows) > 1 or args.get('sort') else list(
            dict.fromkeys([*merged[0], *merged[1]]))
        good, words = str(args.get('good') or '').lower(), f'{planned} {actual}'
        less = (True if re.search(r'less|low|少|低|省', good) else False if re.search(r'more|high|多|高', good) else None)

        def costs(key):
            if less is not None:
                return less
            text = ' '.join(map(str, shown[key]))
            return bool(planning.COSTS.search(text) and not planning.INCOME.search(text)
                        or not planning.INCOME.search(text) and planning.COSTS.search(words))
        body, verdicts = [], []
        for n, key in enumerate(keys, 2):
            p, a, wide = merged[0].get(key), merged[1].get(key), len(rows)
            c1, c2, c3 = (excel.letters(wide + i) for i in (1, 2, 3))
            verdicts.append(planning.judge(p, a, costs(key), limit))
            body.append([*map(excel.plain, shown[key]), p, a, f'={c2}{n}-{c1}{n}', f'=IF({c1}{n}=0,"",{c2}{n}/{c1}{n})', verdicts[-1]])
        end = len(body) + 1
        body.append(['合计', *[None] * (len(rows) - 1), f'=SUM({c1}2:{c1}{end})', f'=SUM({c2}2:{c2}{end})', f'={c2}{end + 1}-{c1}{end + 1}',
                     f'=IF({c1}{end + 1}=0,"",{c2}{end + 1}/{c1}{end + 1})', None])
        made = self.new_sheet(book, args.get('to') or args.get('new_sheet') or '预算对比')
        look = self.look_of(table, table.names[table.index(actual)])
        names = [*titles, '预算', '实际', '差额', '完成率', '判断']
        self.put(made, 1, 1, [names, *body], live=True)
        self.dress(made, 1, 1, len(body) + 1, len(names), [*[''] * len(rows), look, look, look, '0.0%', ''], total=True)
        self.freeze(made, 1)
        self.origin(made, f'预算：{plan.where}·{planned}；实际：{table.where}·{actual}；差 {limit:.0%} 以内算正常')
        self.source = str(made.Name)
        sums = [math.fsum(m.values()) for m in merged]
        for side, other, words in ((0, 1, 'no actual figure'), (1, 0, 'no plan')):
            lost = ['/'.join(map(show, shown[k])) for k in merged[side] if k not in merged[other]]
            if lost:
                near = matching.Names(['/'.join(map(show, shown[k])) for k in merged[other]])
                like = [f'{x} ~ {n[0][1]}' for x in lost if (n := near.near(x, 1))]
                self.notes.append(f'{len(lost)} have {words}: {", ".join(lost[:8])}' + (f'. Perhaps only spelled differently: {"; ".join(like[:5])}' if like else ''))
        off = [(k, v) for k, v in zip(keys, verdicts) if v not in ('', '正常')]
        off.sort(key=lambda i: -abs(merged[1].get(i[0], 0) - merged[0].get(i[0], 0)))
        return (f'Plan {show(sums[0])}, actual {show(sums[1])}, difference {show(tables.clean_float(sums[1] - sums[0]))}'
                + (f', reached {sums[1] / sums[0]:.1%}' if sums[0] else '') + f'. {len(keys)} lines on the new sheet "{made.Name}", {len(off)} of them more than {limit:.0%} off:\n'
                + '\n'.join(f'{"/".join(map(show, shown[k]))}: plan {show(merged[0].get(k))}, actual {show(merged[1].get(k))}, {v}' for k, v in off[:15])
                + (f'\n... {len(off) - 15} more' if len(off) > 15 else ''))

    def _one_measure(self, table, option):
        there = [c.name for c in tables.measures(table)]
        if len(there) != 1:
            raise OfficeError(f'Say which column of "{table.where}" to use: "{option}":"...". It has {", ".join(there) or "no numbers"}')
        return there[0]

    # -- why a figure changed --------------------------------------------------------------------------
    def _two_states(self, table, args, value):
        """({row numbers}, {row numbers}, names of both): the rows before and after, or two columns."""
        first, second = args.get('from'), args.get('until')
        given = args.get('date') or args.get('col')
        name = table.names[table.index(given)] if given else next((c.name for c in table.columns if c.kind == 'date'), None)
        if name is None and first and second:
            name = next((c.name for c in table.columns if {tables.fold(show(first)), tables.fold(show(second))}
                         <= {tables.fold(show(v)) for v in table.values(c.name)}), None)
        if name is None:
            raise OfficeError('Say what to compare: "date":"日期","from":"2026-02","until":"2026-03", or "col":"期间" with two of its values')
        key = tables.key_of(given or name, table)
        kind, at = table.column(key.column).kind, table.index(key.column)
        groups = {}
        for r, row in enumerate(table.rows):
            if not blank(row[at]):
                groups.setdefault(tables.bucket(row[at], key, kind), []).append(r)
        order = sorted(groups, key=lambda b: (b[0], tables.natural_text(b[1])))
        labels = [b[1] for b in order]
        if first is None and second is None:
            if len(order) < 2:
                raise OfficeError(f'{key.title} has only one period')
            if key.unit and (short := self._unfinished(table, at, order[-1], key.unit)):
                order, labels = order[:-1], labels[:-1]
                self.notes.append(f'{short}, so the two periods before it are compared')
                if len(order) < 2:
                    raise OfficeError(f'{key.title} has only one complete period')
            pick = [order[-2], order[-1]]
        else:
            if first is None or second is None:
                raise OfficeError('Give both: "from":"2026-02","until":"2026-03"')
            pick = []
            for text in (first, second):
                ours, theirs = self._canon([[text], labels])
                found = [b for b, l in zip(order, labels) if theirs[l] == ours[text]]
                if not found and kind == 'date':
                    found = [b for b in order if b[2] is not None and (d := tables.to_date(text)) is not None and b[2] <= d < b[3]]
                if len(found) != 1:
                    raise OfficeError(f'"{text}" is not in {key.title}. There are: {", ".join(map(show, labels[-24:]))}')
                pick += found
        return groups[pick[0]], groups[pick[1]], [show(b[1]) for b in pick], key.column

    @staticmethod
    def _unfinished(table, at, last, unit):
        """A sentence when the last period has clearly not come to its end yet."""
        if unit not in ('month', 'quarter', 'year', 'week'):
            return ''
        days = [d for d in (tables.comparable(row[at], 'date') for row in table.rows if not blank(row[at])) if d is not None]
        ends, step = {}, {'week': 7, 'month': 30.4, 'quarter': 91.3, 'year': 365.2}[unit]
        key = tables.Key('', unit)
        for d in days:
            b = tables.bucket(d, key, 'date')
            ends[b] = max(ends.get(b, 0), d)
        left = {b: b[3] - 1 - math.floor(d) for b, d in ends.items()}
        others = sorted(v for b, v in left.items() if b != last)
        if not others or left[last] <= others[len(others) // 2] + step * .1 + 1 or left[last] <= others[-1]:
            return ''
        return f'{last[1]} ends in the data on {show(ends[last], "date")} and is not complete'

    def op_reasons(self, args):
        """Which items made a figure rise or fall between two periods, and whether quantity or price did it."""
        sheet, table = self.list_of(args)
        if args.get('from') and args.get('to') and not args.get('until'):  # "to" names the period here, not the new sheet
            args = {**args, 'until': args['to'], 'to': None}
        value = table.names[table.index(args['value'])] if args.get('value') else self._one_measure(table, 'value')
        rows0, rows1, words, period = self._two_states(table, args, value)
        if args.get('where'):
            keep = set(tables.select(table, args['where'], excel.any_of(args)))
            rows0, rows1 = [r for r in rows0 if r in keep], [r for r in rows1 if r in keep]
        at = table.index(value)

        def sums(rows, col, of):
            out = {}
            for r in rows:
                key = '(空)' if blank(table.rows[r][col]) else show(table.rows[r][col])
                out[key] = out.get(key, 0) + (to_number(table.rows[r][of]) or 0)
            return out
        whole = [math.fsum(to_number(table.rows[r][at]) or 0 for r in rows) for rows in (rows0, rows1)]
        change = whole[1] - whole[0]
        by = [table.names[table.index(n)] for n in tables._as_list(args.get('by'))] or [
            c.name for c in table.columns if c.kind in ('text', 'bool') and c.role != 'id' and 2 <= c.distinct <= 200 and c.name != period][:6]
        if not by:
            raise OfficeError('Say what may be the reason: "by":["地区","产品"]')
        body, told = [], []
        for name in by:
            com.check()
            col = table.index(name)
            parts = planning.parts_of_change(sums(rows0, col, at), sums(rows1, col, at))
            if abs(math.fsum(p[3] for p in parts) - change) > 1e-6 * max(1, abs(whole[0]), abs(whole[1])):
                raise OfficeError(f'Nothing was written: the parts by {name} do not add up to the change')
            body += [[name, *line] for line in parts]
            with_it = [p for p in parts if p[3] * change > 0][:3]
            against = [p for p in parts if p[3] * change < 0][:2]

            def said(p):
                state = ', new' if not p[1] and p[2] else ', gone' if p[1] and not p[2] else ''
                return f'{p[0]} {p[3]:+,.10g}'.replace('+-', '-') + (f' ({p[4]:.0%} of the change{state})' if p[4] is not None else state)
            told.append((abs(math.fsum(p[3] for p in with_it[:2])), f'- by {name}: ' + '; '.join(map(said, with_it))
                         + (f'. Against it: {"; ".join(map(said, against))}' if against else '')))
        if args.get('quantity'):
            count, col = table.index(args['quantity']), table.index(by[0])
            both = []
            for rows in (rows0, rows1):
                q, v = sums(rows, col, count), sums(rows, col, at)
                both.append({k: (q[k], v[k]) for k in q})
            parts, _ = planning.price_and_volume(*both)
            body += [['数量和价格', k, None, None, v, v / change if abs(change) > 1e-9 else None] for k, v in parts.items() if abs(v) > 1e-9]
            told.append((float('inf'), f'- quantity and price (prices are {value} per {table.names[count]}, by {by[0]}): ' + '; '.join(f'{k} {tables.clean_float(round(v, 2)):+,}' for k, v in parts.items() if abs(v) > 1e-9)))
        made = self.new_sheet(sheet.Parent, args.get('to') or args.get('new_sheet') or '变化原因')
        look = self.look_of(table, value)
        self.write_table(made, ['维度', '项目', words[0], words[1], '变化', '占总变化'], body, looks=['', '', look, look, look, '0.0%'])
        self.origin(made, f'来源：{self.span(table).replace("$", "")}，{value}，{words[0]} 对 {words[1]}')
        self.source = table.where
        rate = f' ({change / whole[0]:+.1%})' if whole[0] else ''
        return (f'{value}: {words[0]} {show(tables.clean_float(whole[0]))}, {words[1]} {show(tables.clean_float(whole[1]))}, change {show(tables.clean_float(change))}{rate}. '
                f'All parts are on the new sheet "{made.Name}". The parts say where the change happened, not yet why:\n'
                + '\n'.join(text for _, text in sorted(told, key=lambda t: -t[0])))

    # -- what comes next -------------------------------------------------------------------------------
    def _series(self, table, args, value):
        """(labels, values, unit, labels of the next periods) in the order of time, without a last period that is not over."""
        given = args.get('date') or args.get('x')
        name = table.names[table.index(given if not isinstance(given, dict) else given.get('col'))] if given and tables.fold(str(given)) in map(tables.fold, map(str, table.names)) else None
        if not given:
            name = given = next((c.name for c in table.columns if c.kind == 'date'), None) or next(
                (n for n in table.names if (vals := [v for v in table.values(n) if not blank(v)]) and all(reports.period(show(v).replace(',', '')) for v in vals)), None)
        if given is None:
            raise OfficeError('Say which column holds the time: "date":"日期" (days, months like 2026年3月 or 3月). Months that stand beside each other become rows with unpivot first')
        if name is None:
            name = tables.key_of(given, table).column
        at, picked = table.index(value), tables.select(table, args.get('where'), excel.any_of(args))
        kind, col = table.column(name).kind, table.index(name)
        ahead = max(1, min(60, int(to_number(args.get('periods') or args.get('ahead')) or 3)))
        if kind == 'date':
            key = tables.key_of({'col': name, 'by': args.get('by')} if args.get('by') else given, table)
            if key.unit == 'weekday':
                raise OfficeError('Weekdays do not follow each other in time. Use day, week, month, quarter or year')
            sums = {}
            for r in picked:
                if not blank(table.rows[r][col]) and (v := to_number(table.rows[r][at])) is not None:
                    b = tables.bucket(table.rows[r][col], key, 'date')
                    if b[2] is not None:
                        sums[b] = sums.get(b, 0) + v
            if not sums:
                raise OfficeError(f'{name} and {value} have no rows with a date and a number')
            order = sorted(sums)
            if not truthy(args.get('complete')) and len(order) > 2 and (short := self._unfinished(table, col, order[-1], key.unit)):
                self.notes.append(f'{short}, so it was left out ({show(sums[order[-1]])} so far); "complete":true keeps it')
                order = order[:-1]
            out, gaps, b = [], [], order[0]
            while b[0] <= order[-1][0]:
                if b not in sums:
                    gaps.append(b[1])
                out.append((b[1], sums.get(b, 0)))
                b = tables.bucket(b[3], key, 'date')
                if len(out) > 2000:
                    raise OfficeError('More than 2000 periods. Use a longer one: "by":"month"')
            if gaps:
                self.notes.append(f'{len(gaps)} periods have no rows and count as 0: {", ".join(gaps[:8])}. If they are only missing, the forecast is too low')
            coming = []
            for _ in range(ahead):
                coming.append(b[1])
                b = tables.bucket(b[3], key, 'date')
            return [l for l, _ in out], [v for _, v in out], key.unit, coming
        sums = {}
        for r in picked:
            if (when := reports.period(show(table.rows[r][col]).replace(',', ''))) and (v := to_number(table.rows[r][at])) is not None:
                sums[when] = sums.get(when, 0) + v
        units = {w[2] for w in sums}
        if len(units) != 1 or len({w[0] is None for w in sums}) != 1:
            raise OfficeError(f'{name} does not hold periods of one kind that follow each other')
        unit = units.pop()
        size = {'月': 12, '季': 4}.get(unit, 0)
        place = {((w[0] or 0) * size + w[1] - 1) if size else w[1]: v for w, v in sums.items()}
        first, last = min(place), max(place)
        if lost := [n for n in range(first, last + 1) if n not in place]:
            if len(lost) > .2 * (last - first + 1):
                raise OfficeError(f'{name} has too many gaps for a forecast')
            self.notes.append(f'{len(lost)} periods are missing and count as 0')
        dated = next(iter(sums))[0] is not None

        def word(n):
            if not size:
                return f'{n}{unit}'
            year, number = divmod(n, size)
            text = f'{number + 1}月' if unit == '月' else f'第{number + 1}季度'
            return f'{year}年{text}' if dated else text if not year else f'次年{text}'
        return ([word(n) for n in range(first, last + 1)], [place.get(n, 0) for n in range(first, last + 1)],
                {'月': 'month', '季': 'quarter', '年': 'year', '周': 'week', '天': 'day', '日': 'day'}.get(unit, ''), [word(last + 1 + k) for k in range(ahead)])

    def op_forecast(self, args):
        """The next periods, with the method that was closest on the last known ones, and how far off it was there."""
        sheet, table = self.list_of(args)
        value = table.names[table.index(args['value'])] if args.get('value') else self._one_measure(table, 'value')
        labels, values, unit, coming = self._series(table, args, value)
        season = planning.SEASONS.get(unit, 0)
        got = planning.forecast(values, len(coming), season)
        whole = all(float(v).is_integer() for v in values)
        digits = 0 if whole or max(map(abs, values)) >= 1000 else 2
        made = self.new_sheet(sheet.Parent, args.get('to') or args.get('new_sheet') or '预测')
        rows = [[l, v, None, None, None] for l, v in zip(labels, values)]
        rows += [[l, None, round(v, digits), round(a, digits), round(b, digits)] for l, v, a, b in zip(coming, got['values'], got['low'], got['high'])]
        look = '#,##0.00' if digits else '#,##0'
        self.write_table(made, ['期间', '实际', '预测', '低位', '高位'], rows, looks=['', look, look, look, look])
        error = f'{got["error"]:.1%}' if got['error'] is not None else 'unknown'
        method = planning.METHOD_NAMES[got['method']]
        self.origin(made, f'来源：{self.span(table).replace("$", "")}，{value}\n方法：{method}（在最近 {got["tried"]} 期上试算，平均误差 {error}）\n低位和高位：按过去的误差估计，约八成情况落在中间')
        end = len(rows) + 1
        shown = max(2, end - 60)
        data = excel.quoted(str(made.Name))
        parts = [(f'={data}$' + c + '$1', made.Range(f'A{shown}:A{end}'), made.Range(f'{c}{shown}:{c}{end}'), None) for c in 'BCDE']
        self._draw((made, 420, 20, 560, 300), 'line', parts, f'{value}：实际和预测', ['', look], legend=True)
        if len(values) < 8:
            self.notes.append(f'Only {len(values)} periods are known, so this is a rough guess')
        if season and len(values) < 2 * season and season <= 12:
            self.notes.append('There are less than two full years, so seasons could not be told from the trend' if season == 12 else 'There is little history, so repeating patterns may be missed')
        if got['error'] is not None and got['error'] > .3:
            self.notes.append(f'On known periods it was off by {error} on average. Say that this forecast is uncertain')
        self.source = table.where
        return (f'Forecast of {value} on the new sheet "{made.Name}" with a chart, method: {method}, tried on the last {got["tried"]} known periods with a mean error of {error}:\n'
                + '\n'.join(f'{l}: {v:,.{digits}f} (between {a:,.{digits}f} and {b:,.{digits}f} in about 8 of 10 cases)' for l, v, a, b in zip(coming, got['values'], got['low'], got['high']))
                + f'\nLast known: {labels[-1]} {show(tables.clean_float(values[-1]))}. It only carries the past forward; what is planned or new is not in it')

    # -- rows that look wrong --------------------------------------------------------------------------
    def op_anomalies(self, args):
        """Rows to look at: unusual amounts, double entries, numbers that are missing or double, dates out of line."""
        sheet, table = self.list_of(args)
        values = [table.names[table.index(n)] for n in tables._as_list(args.get('values') or args.get('value'))] or [
            c.name for c in sorted(tables.measures(table), key=lambda c: not _AMOUNT.search(str(c.name)))][:4]
        day = table.names[table.index(args['date'])] if args.get('date') else next((c.name for c in table.columns if c.kind == 'date'), None)
        name = self._party(table, args.get('name'))
        number = table.names[table.index(args['number'])] if args.get('number') else next(
            (c.name for c in table.columns if _NUMBER.search(str(c.name)) and c.distinct >= .9 * max(1, c.filled) and c.filled >= .9 * len(table.rows)), None)
        by = table.names[table.index(args['by'])] if args.get('by') else None
        days = to_number(args.get('days'))
        found, kinds = planning.anomalies(table, values, by, name, day, number, 7 if days is None else days, tables.serial(datetime.now()))
        tried = ', '.join(filter(None, [f'amounts in {", ".join(values)}' if values else '', f'by {by}' if by else '', f'double entries by {name}' if name else '', f'dates in {day}' if day else '', f'numbers in {number}' if number else '']))
        if not found:
            return f'Nothing unusual in {len(table.rows):,} rows of "{table.where}". Looked at: {tried}'

        def told(text):
            return re.sub(r'\{(\d+)\}', lambda m: str(line_of(table, int(m[1]))), text)
        made = self.new_sheet(sheet.Parent, args.get('to') or args.get('new_sheet') or '可疑记录')
        looks = [self.look_of(table, c.name) if c.kind == 'number' and c.role != 'id' else 'yyyy-mm-dd' if c.kind == 'date' else '' for c in table.columns]
        self.write_table(made, ['行号', '问题', '列', '说明', *table.names],
                         [[line_of(table, r), kind, col, told(what), *table.rows[r]] for r, kind, col, what, _ in found[:5000]], looks=['0', '', '', '', *looks])
        self.origin(made, f'来源：{self.span(table).replace("$", "")}。这些只是值得看一眼的记录，不一定有错')
        self.source = table.where
        return (f'{len(found)} things to look at in {len({r for r, *_ in found}):,} of {len(table.rows):,} rows, on the new sheet "{made.Name}": '
                + ', '.join(f'{k} {n}' for k, n in kinds.most_common()) + f'. Looked at: {tried}. They are unusual, not proven wrong:\n'
                + '\n'.join(f'row {line_of(table, r)}: {kind} {col}, {told(what)}' for r, kind, col, what, _ in found[:14])
                + (f'\n... {len(found) - 14} more' if len(found) > 14 else ''))
