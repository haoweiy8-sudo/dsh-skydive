"""Reports, questions over several tables, other shapes of a table, and options that must never be dropped. No Office needed."""
import own_home  # noqa: F401  (first: keeps the tests out of the real memory)
import ast
import math
from pathlib import Path
import random
import unittest

import com
import engine
import excel
import options
import reports
import tables
from com import OfficeError
from tables import DataError

HOME = Path(excel.__file__).parent
REPORT = [['华东公司2026年第一季度销售月报', None, None, None, None, None], ['单位：万元', None, None, None, '制表人：小李', None],
          ['部门', '产品', '1月', None, '2月', None], [None, None, '计划', '实际', '计划', '实际'],
          ['市场部', '笔记本', 100, 95, 110, 120], [None, '显示器', 50, 55, 50, 48], ['小计', None, 150, 150, 160, 168],
          ['技术部', '笔记本', 80, 90, 85, 80], [None, '键盘', 20, 18, 22, 25], ['小计', None, 100, 108, 107, 105],
          ['合计', None, 250, 258, 267, 273], ['审核：王', None, None, None, None, None]]


def table_of(rows, where='表', **more):
    table = tables.read_table(rows, **more)
    table.where = where
    return table


class ReportTests(unittest.TestCase):
    def test_a_report_with_two_header_rows_unit_and_subtotals_becomes_a_list(self):
        table = table_of(REPORT)
        self.assertEqual(table.names, ['部门', '产品', '1月-计划', '1月-实际', '2月-计划', '2月-实际'])
        self.assertEqual((table.top, table.head, table.unit), (4, 2, '万元'))
        self.assertEqual(table.index('1月实际'), 3, 'the way people say it')
        with self.assertRaises(DataError):
            table.index('实际')  # two columns could be meant
        self.assertTrue(reports.needs_work(table))
        flat, told, wrong = reports.flatten(table)
        self.assertEqual([r[:2] for r in flat.rows], [['市场部', '笔记本'], ['市场部', '显示器'], ['技术部', '笔记本'], ['技术部', '键盘']])
        self.assertEqual(wrong, [])
        self.assertIn('all 12 totals', ' '.join(told))
        self.assertEqual(tables.summarize(flat, ['部门'], ['1月-实际:sum']).matrix()[1], [['市场部', 150], ['技术部', 108]])
        self.assertEqual(flat.places, [5, 6, 8, 9])

    def test_a_wrong_total_of_the_report_is_found(self):
        rows = [list(r) for r in REPORT]
        rows[9][5] = 999
        wrong = reports.flatten(table_of(rows))[2]
        self.assertEqual(len(wrong), 1)
        self.assertIn('999', wrong[0])
        self.assertIn('105', wrong[0])

    def test_three_header_rows_with_merged_cells(self):
        rows = [['地区', '2025年', None, None, None], [None, '上半年', None, '下半年', None], [None, '线上', '线下', '线上', '线下'],
                ['华东', 1, 2, 3, 4], ['华北', 5, 6, 7, 8]]
        merged = [(0, 0, 2, 0), (0, 1, 0, 4), (1, 1, 1, 2), (1, 3, 1, 4)]
        for given in (merged, ()):
            table = table_of(rows, merged=given)
            self.assertEqual(table.names[1:], ['2025年-上半年-线上', '2025年-上半年-线下', '2025年-下半年-线上', '2025年-下半年-线下'], given)
            self.assertEqual(len(table.rows), 2)

    def test_merged_names_go_down_but_empty_cells_of_a_plain_list_stay_empty(self):
        rows = [['部门', '姓名', '额'], ['甲', '张', 1], [None, '李', 2], ['乙', '王', 3], [None, '赵', 4]]
        plain = table_of(rows)
        self.assertFalse(reports.needs_work(plain), 'nobody said that these belong to the row above')
        table = table_of(rows, merged=[(1, 0, 2, 0)])
        flat = reports.flatten(table)[0]
        self.assertEqual([r[0] for r in flat.rows], ['甲', '甲', '乙', None])

    def test_plain_lists_are_left_alone(self):
        for rows in ([['项目', '额'], ['月度数据汇总', 5], ['会议', 7], ['出差', 1]],
                     [['名称', '类别', '备注'], ['甲', '一', '好'], ['乙', '二', None], ['丙', '三', '差']],
                     [['日期', '单号', '金额'], [46000, 'A1', 5], [46001, 'A2', 6], [46002, 'A3', 9]]):
            table = table_of(rows)
            self.assertFalse(reports.needs_work(table), rows)
            self.assertEqual((table.head, len(table.rows)), (1, len(rows) - 1), rows)

    def test_odd_reports(self):
        n = None
        for rows, names, count, unit in (
                ([['部门', '收入', n, '利润', n], [n, 2024, 2025, 2024, 2025], ['甲', 5, 6, 1, 2], ['乙', 7, 8, 3, 4]],
                 ['部门', '收入-2024', '收入-2025', '利润-2024', '利润-2025'], 2, ''),
                ([['部门', '产品', '收入', '利润率'], [n, n, '(万元)', '(%)'], ['甲', 'x', 5, .1], ['乙', 'y', 6, .2]],
                 ['部门', '产品', '收入(万元)', '利润率(%)'], 2, ''),
                ([['部门', 2024, 2025], ['甲', 5, 6], ['乙', 7, 8], ['丙', 1, 2]], ['部门', '2024', '2025'], 3, ''),
                ([['执行情况表', n, n, n], ['编制单位：财务部', n, '日期：2026-03-31', n], ['科目', '预算', '执行', '执行率'],
                  ['差旅', 100, 80, .8], ['办公', 50, 20, .4], ['合计', 150, 100, .667]], ['科目', '预算', '执行', '执行率'], 2, ''),
                ([['收支表（单位：人民币万元）', n, n], ['科目', '预算', '执行'], ['差旅', 100, 80], ['办公', 50, 20]], ['科目', '预算', '执行'], 2, '人民币万元'),
                ([['部门', '2026-01-01', '2026-02-01'], ['甲', 5, 6], ['乙', 7, 8]], ['部门', '2026-01-01', '2026-02-01'], 2, ''),
                ([['任务', '开始', '结束'], ['甲', '2026-01-01', '2026-02-01'], ['乙', '2026-01-05', '2026-02-07']], ['任务', '开始', '结束'], 2, ''),
                ([['月份', '收入'], ['1月', 5], ['2月', 6], ['一季度累计', 11], ['4月', 3]], ['月份', '收入'], 3, ''),
                ([['部门', '产品', '额'], ['甲合计', n, 11], ['甲', 'x', 5], ['甲', 'y', 6], ['乙合计', n, 7], ['乙', 'x', 7]], ['部门', '产品', '额'], 3, ''),
                ([['大区', '店', '额'], ['东', 'a', 1], ['东', 'b', 2], ['小计', n, 3], ['西', 'c', 4], ['小计', n, 4], ['合计', n, 7], ['北', 'd', 5],
                  ['小计', n, 5], ['总计', n, 12]], ['大区', '店', '额'], 4, '')):
            table = table_of(rows)
            flat, _, wrong = reports.flatten(table)
            self.assertEqual((table.names, len(flat.rows), table.unit, wrong), (names, count, unit, []), rows)

    def test_a_statement_with_levels_is_told(self):
        rows = [['项目', '金额'], ['一、营业收入', 11], ['主营业务', 5], ['其他业务', 6], ['二、支出', 3], ['房租', 3]]
        self.assertIn('一、营业收入', reports.levels(table_of(rows)))
        self.assertEqual(reports.levels(table_of([['项目', '金额'], ['主营业务', 5], ['其他业务', 6], ['房租', 11]])), '')

    def test_columns_to_rows_and_back(self):
        flat = reports.flatten(table_of(REPORT))[0]
        long, empty = reports.unpivot(flat, names=['月份', '指标'], value='金额')
        self.assertEqual((long.names, len(long.rows), empty), (['部门', '产品', '月份', '指标', '金额'], 16, 0))
        self.assertIn(['技术部', '键盘', '2月', '实际', 25], long.rows)
        names, rows, twice = reports.spread(long, ['部门', '产品', '指标'], '月份', '金额')
        self.assertEqual((names, len(rows), twice), (['部门', '产品', '指标', '1月', '2月'], 8, 0))
        self.assertEqual(sum(r[3] + r[4] for r in rows), sum(sum(r[2:]) for r in flat.rows))
        self.assertEqual(reports.spread(long, ['部门'], '月份', '金额')[2], 4, 'cells with several records are counted')

    def test_periods(self):
        for label, before, year in (('2025年1月', (2024, 12, '月'), (2024, 1, '月')), ('3月', (None, 2, '月'), None),
                                    ('1月', None, None), ('2025Q1', (2024, 4, '季'), (2024, 1, '季')), ('第三季度', (None, 2, '季'), None),
                                    ('2025-07', (2025, 6, '月'), (2024, 7, '月')), ('2025年', (None, 2024, '年'), (None, 2024, '年'))):
            here = reports.period(label)
            self.assertEqual((reports.earlier(here), reports.earlier(here, True)), (before, year), label)
        self.assertIsNone(reports.period('笔记本'))


class SummaryTests(unittest.TestCase):
    def setUp(self):
        random.seed(5)
        self.rows = [[random.choice('甲乙丙'), f'员工{i % 12}', random.randint(1, 999), 45658 + i] for i in range(730)]
        self.table = tables.read_table([['部门', '姓名', '额', '日期']] + self.rows, dates=[3])
        self.table.where = '明细'

    def right(self):
        sums = {}
        for part, name, value, _ in self.rows:
            sums[part, name] = sums.get((part, name), 0) + value
        return sums

    def test_the_first_three_of_every_department(self):
        with self.assertRaises(DataError) as told:
            tables.summarize(self.table, ['部门', '姓名'], ['额:sum'], top=3)
        self.assertIn('"per":"部门"', str(told.exception))
        got = tables.summarize(self.table, ['部门', '姓名'], ['额:sum'], top=3, per='部门')
        sums, right = self.right(), {}
        for part in '甲乙丙':
            limit = sorted((v for (p, _), v in sums.items() if p == part), reverse=True)[2]
            right.update({k: v for k, v in sums.items() if k[0] == part and v >= limit})
        self.assertEqual({(g[0], g[1]): g[2] for g in got.matrix()[1]}, right)
        self.assertEqual(got.whole[0], sum(r[2] for r in self.rows))
        self.assertEqual(got.cut, len(sums) - len(right))

    def test_shares_changes_and_running_sums_are_right_or_refused(self):
        months = tables.summarize(self.table, ['日期:month'], ['额:sum'])
        (n, title, _, lines), = excel.Excel._beside(months, self.table, 'yoy')
        self.assertEqual((n, title, lines[:12]), (0, '同比', [None] * 12))
        self.assertEqual(lines[12], '=IF(N({c}2)>0,{c}{r}/{c}2-1,"")', '2026-01 against 2025-01')
        two = tables.summarize(self.table, ['部门', '日期:month'], ['额:sum'], sort='key')
        lines = excel.Excel._beside(two, self.table, 'growth')[0][3]
        first = [i for i, g in enumerate(two.groups) if g[1][1] == '2025-01']
        self.assertEqual([lines[i] for i in first], [None] * 3, 'the first month of a department has none before it')
        self.assertEqual([v.partition(':')[0] for v in excel.Excel._beside(two, self.table, 'running')[0][3]][first[1]], f'=SUM({{c}}${first[1] + 2}')
        few = tables.summarize(self.table, ['姓名'], ['额:sum'], top=3)
        self.assertIn(str(sum(r[2] for r in self.rows)), excel.Excel._beside(few, self.table, 'share')[0][3][0], 'a share of everything, not of the first three')
        for flag, rows in (('growth', ['姓名']), ('yoy', ['日期:week']), ('yoy', ['日期:weekday'])):
            with self.assertRaises(OfficeError):
                excel.Excel._beside(tables.summarize(self.table, rows, ['额:sum']), self.table, flag)

    def test_cells_that_are_no_numbers_are_told(self):
        table = table_of([['部门', '额']] + [['甲', i] for i in range(30)] + [['乙', '待定']])
        told = ' '.join(excel.Excel._add_up(tables.summarize(table, ['部门'], ['额:sum']), table, {}))
        self.assertIn('B32 (待定)', told)
        self.assertIn('435', told)


class EngineTests(unittest.TestCase):
    def setUp(self):
        random.seed(9)
        self.orders = [[i, f'{random.randint(1, 20):05}', random.randint(1, 9), random.randint(1, 5000) / 4, 45658 + i % 500]
                       for i in range(600)]
        self.clients = [[f'{i:05}', random.choice(['华东', '华北'])] for i in range(1, 19)]
        self.base = engine.Engine()
        self.base.add('订单', tables.read_table([['单号', '客户编号', '数量', '单价', '日期']] + self.orders, dates=[4]))
        self.base.add('客户', tables.read_table([['客户编号', '地区']] + self.clients))

    def test_a_join_with_a_ratio_agrees_with_a_separate_calculation(self):
        area, right = dict(map(tuple, self.clients)), {}
        for _, client, count, price, _ in self.orders:
            part = right.setdefault(area.get(client), [0, 0, 0])
            part[0] += count * price
            part[1] += count
            part[2] += 1
        names, rows, told = self.base.ask('select 地区, sum(数量*单价) as 额, sum(数量)/count(*) as 每单 from 订单 o left join 客户 c '
                                          'on o.客户编号=c.客户编号 group by 地区')
        self.assertEqual((names, told), (['地区', '额', '每单'], []))
        self.assertEqual(len(rows), 3)
        for place, total, each in rows:
            self.assertAlmostEqual(total, right[place][0], 6)
            self.assertAlmostEqual(each, right[place][1] / right[place][2], 9)

    def test_days_and_running_sums(self):
        rows = self.base.ask("select ym(日期) m, sum(数量) n, sum(sum(数量)) over (order by ym(日期)) r from 订单 where 日期>='2025-03-01' group by m order by m")[1]
        self.assertEqual(rows[0][0], '2025-03')
        self.assertEqual(rows[-1][2], sum(r[2] for r in self.orders if r[4] >= 45717))
        got, days = engine.back(self.base.ask('select 日期, 单号 from 订单 order by 单号 limit 2')[1])
        self.assertEqual((days, got[0][0]), ({0}, 45658))

    def test_an_answer_that_is_one_of_several_is_marked(self):
        for sql in ('select 客户编号, 单号, sum(数量) n from 订单 group by 客户编号', 'select 单号 from 订单 order by 数量 desc limit 5'):
            self.assertIn('NOT CERTAIN', ' '.join(self.base.ask(sql)[2]), sql)
        self.assertEqual(self.base.ask('select 客户编号, sum(数量) from 订单 group by 客户编号')[2], [])

    def test_only_reading_is_possible(self):
        for sql in ('delete from 订单', 'drop table 订单', "attach 'c:/x.db' as x", 'select 1; select 2', 'pragma user_version',
                    "select load_extension('x')", 'create table x(a)', 'select "没有这列" from 订单', '', "vacuum into 'c:/x.db'"):
            with self.assertRaises(DataError, msg=sql):
                self.base.ask(sql)
        self.base.limit = .5
        with self.assertRaises(DataError) as told:
            self.base.ask('with recursive a(x) as (select 1 union all select x+1 from a) select count(*) from a')
        self.assertIn('No answer within', str(told.exception))

    def test_stop_ends_a_question(self):
        def stop():
            raise com.Declined('stopped')
        self.base.ask('select 1 from 订单')
        self.base.check = stop
        with self.assertRaises(com.Declined):
            self.base.ask('with recursive a(x) as (select 1 union all select x+1 from a) select count(*) from a')

    def test_texts_that_are_no_numbers_are_told(self):
        self.base.add('杂', tables.read_table([['名', '额']] + [['甲', i] for i in range(40)] + [['乙', '待定']]))
        _, rows, told = self.base.ask('select sum(额) from 杂')
        self.assertEqual(rows, [[math.fsum(range(40))]])
        self.assertIn('1 values in "额"', ' '.join(told))


def options_in_code(file, name):
    """{step: the options that its code reads}, followed through the helpers that get the same dictionary."""
    tree = ast.parse((HOME / file).read_text('utf-8'))
    classes = {n.name: n for n in tree.body if isinstance(n, ast.ClassDef)}
    chain, methods = [classes[name]], {}
    for base in classes[name].bases:
        if isinstance(base, ast.Name) and base.id in classes:
            chain.insert(0, classes[base.id])
        elif isinstance(base, ast.Attribute):
            other = ast.parse((HOME / f'{base.value.id}.py').read_text('utf-8'))
            chain.insert(0, next(n for n in other.body if isinstance(n, ast.ClassDef) and n.name == base.attr))
    for part in chain:
        methods.update({m.name: m for m in part.body if isinstance(m, ast.FunctionDef)})
    functions = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}

    def words(node, scope):
        """The names a key can have: itself, or those that a loop goes through."""
        if isinstance(node, ast.Constant):
            return {node.value}
        if not isinstance(node, ast.Name):
            return set()
        out = set()
        for loop in ast.walk(scope):
            if isinstance(loop, (ast.For, ast.comprehension)):
                first = loop.target.elts[0] if isinstance(loop.target, ast.Tuple) else loop.target
                if isinstance(first, ast.Name) and first.id == node.id and isinstance(loop.iter, (ast.Tuple, ast.List)):
                    for e in loop.iter.elts:
                        e = e.elts[0] if isinstance(e, ast.Tuple) else e
                        out |= {e.value} if isinstance(e, ast.Constant) else set()
        return out

    def keys(function, var, seen):
        if (function.name, var) in seen:
            return set()
        seen.add((function.name, var))
        out = set()
        for n in ast.walk(function):
            if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == 'get'
                    and isinstance(n.func.value, ast.Name) and n.func.value.id == var):
                out |= words(n.args[0], function)
            elif isinstance(n, ast.Subscript) and isinstance(n.value, ast.Name) and n.value.id == var:
                out |= words(n.slice, function)
            if isinstance(n, ast.Call):
                own = isinstance(n.func, ast.Attribute)
                called = (methods if own else functions).get(n.func.attr if own else getattr(n.func, 'id', None))
                if called:
                    names = [a.arg for a in called.args.args if a.arg != 'self']
                    for p, a in zip(names, n.args):
                        if (isinstance(a, ast.Name) and a.id == var or isinstance(a, ast.Dict)
                                and any(k is None and isinstance(v, ast.Name) and v.id == var for k, v in zip(a.keys, a.values))):
                            out |= keys(called, p, seen)
        return out
    return {m[3:]: keys(f, 'args', set()) for m, f in methods.items() if m.startswith('op_')}


class OptionTests(unittest.TestCase):
    def test_the_list_of_options_is_what_the_code_reads(self):
        for kind, file, name in (('excel', 'excel.py', 'Excel'), ('word', 'documents.py', 'Word'),
                                 ('slides', 'documents.py', 'Slides'), ('files', 'files.py', 'Files')):
            code = options_in_code(file, name)
            self.assertEqual(set(code), set(options.STEPS[kind]), kind)
            for step, read in code.items():
                self.assertEqual(read - set(options.known(kind, step)), set(), f'{kind} {step} reads options that the list lacks')

    def test_an_unknown_option_is_refused_before_anything_happens(self):
        for kind, step, args in (('word', 'replace', {'find': 'a', 'with': 'b', 'colour': 'red'}), ('slides', 'new', {'animation': 'fade'}),
                                 ('excel', 'filter', {'wher': ['a=1']}), ('excel', 'pivot', {'rows': ['a'], 'where': ['b=1']}),
                                 ('files', 'undo', {'files': ['a']})):
            with self.assertRaises(OfficeError) as told:
                options.check(kind, step, args)
            self.assertIn('nothing was done', str(told.exception))
        with self.assertRaises(OfficeError) as told:
            options.check('excel', 'filter', {'wher': ['a=1']})
        self.assertIn('Did you mean "where"', str(told.exception))
        options.check('word', 'replace', {'op': 'replace', 'find': 'a', 'with': '', 'track': False, 'reason': 'x'})

    def test_the_manual_uses_only_options_that_exist(self):
        import json
        import re
        import work
        for kind in ('excel', 'word', 'slides', 'files'):
            for line in work.MANUALS[kind].splitlines():
                for found in re.finditer(r'\{"op":[^{}]*\}', line):
                    args = json.loads(found[0].replace('...', '')) if '...' not in found[0] else {}
                    options.check(kind, str(args.get('op')), args)


if __name__ == '__main__':
    unittest.main()
