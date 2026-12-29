"""Hard office work in the real Excel: reports, several tables, splitting, forms. Every number against a separate calculation.

Each scenario runs in its own process with an Excel of its own and ends only that one. No model is called, no mouse is used.
Run: python -B test/live_reshape.py            all scenarios side by side
     python -B test/live_reshape.py report     one of them
"""
from collections import defaultdict
import csv
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent / f'{Path(sys.argv[0]).stem.replace("_", "-")}-out'
sys.path[:0] = [str(HERE.parent), str(HERE)]
results = []


def check(what, good, more=''):
    results.append(bool(good))
    print('PASS' if good else 'FAIL', what, '' if good else str(more)[:900], flush=True)


class Job:
    def __init__(self, name):
        import own_home  # noqa: F401
        import com
        import office_lock
        import work
        self.com, self.out = com, ROOT / name
        shutil.rmtree(self.out, ignore_errors=True)
        self.out.mkdir(parents=True)
        com.PIDS = set()  # only programs that this test has started are seen
        com.create = office_lock.one_at_a_time(com.create)
        self.tool = work.Work(None, home=self.out / 'home')
        self.tool.files.places = {k: self.out for k in ('desktop', 'documents', 'downloads')}

    def run(self, verb, op, **args):
        """The answer, or "REFUSED ..." when the step did not work."""
        try:
            return self.tool.run(verb, {'op': op, **args}, threading.Event(), 110)
        except self.com.OfficeError as error:
            return f'REFUSED {error}'

    def do(self, op, **args):
        return self.run('excel', op, **args)

    def _inside(self, tool, look):
        def work():
            item = tool.attach(None)
            try:
                return look(item)
            finally:
                tool.app = item = None
        return self.com.WORKER.run(work, 60)

    def word(self, look):
        return self._inside(self.tool.word, look)

    def slides(self, look):
        return self._inside(self.tool.slides, look)

    def cells(self, sheet, area=None, formulas=False):
        def work():
            book = self.tool.excel.attach(None)
            try:
                cells = book.Worksheets(sheet).Range(area) if area else book.Worksheets(sheet).UsedRange
                got = cells.Formula if formulas else cells.Value2
                return [list(r) for r in got] if isinstance(got, tuple) else [[got]]
            finally:
                self.tool.excel.app = None
        return self.com.WORKER.run(work, 30)

    def sheets(self):
        def work():
            book = self.tool.excel.attach(None)
            try:
                return [str(book.Worksheets(i).Name) for i in range(1, book.Worksheets.Count + 1)]
            finally:
                self.tool.excel.app = None
        return self.com.WORKER.run(work, 30)

    def csv(self, name, rows):
        with open(self.out / name, 'w', encoding='utf-8-sig', newline='') as f:
            csv.writer(f).writerows(rows)

    def end(self):
        for pid in self.com.PIDS:
            subprocess.run(['taskkill', '/F', '/PID', str(pid)], capture_output=True)


def near(a, b):
    return a == b or isinstance(a, (int, float)) and isinstance(b, (int, float)) and abs(a - b) <= 1e-6 * max(1, abs(b))


def alike(rows, right):
    return len(rows) == len(right) and all(len(x) == len(y) and all(near(a, b) for a, b in zip(x, y)) for x, y in zip(rows, right))


def report(job):
    """A monthly report as people make it: title, unit, two header rows, merged cells, subtotals, one of them wrong."""
    job.do('new', sheet='月报')
    job.do('write', at='A1', rows=[['华东公司2026年第一季度销售月报', '', '', '', '', ''], ['单位：万元', '', '', '', '制表人：小李', ''],
                                   ['部门', '产品', '1月', '', '2月', ''], ['', '', '计划', '实际', '计划', '实际'],
                                   ['市场部', '笔记本', 100, 95, 110, 120], ['', '显示器', 50, 55, 50, 48], ['小计', '', 150, 150, 160, 168],
                                   ['技术部', '笔记本', 80, 90, 85, 80], ['', '键盘', 20, 18, 22, 25], ['小计', '', 100, 108, 107, 106],
                                   ['合计', '', 250, 258, 267, 273]])
    for area in ('A1:F1', 'A3:A4', 'B3:B4', 'C3:D3', 'E3:F3', 'A5:A6', 'A8:A9'):
        told = job.do('format', range=area, merge=True)
        assert 'REFUSED' not in told, told
    before = job.cells('月报')
    told = job.do('look', sheet='月报')
    check('the report is recognised: columns, unit, subtotals', all(w in told for w in ('1月-实际', '万元', '3 total rows', 'This is a report', 'sum 258', 'WRONG TOTALS')), told)
    told = job.do('summary', sheet='月报', rows=['部门'], values=['1月实际', '2月实际:sum'], to='部门汇总')
    check('sums per department leave the subtotals out', alike(job.cells('部门汇总', 'A2:C4'), [['市场部', 150, 168], ['技术部', 108, 105], ['合计', 258, 273]]),
          (told, job.cells('部门汇总')))
    check('the wrong subtotal of the report is told', 'WRONG TOTALS' in told and '106' in told and '105' in told, told)
    check('the unit is told', '万元' in told, told)
    check('the report itself is unchanged', job.cells('月报') == before)
    check('the sums are formulas on the plain list', 'SUMIFS' in str(job.cells('部门汇总', 'B2', True)), job.cells('部门汇总', 'A1:C4', True))
    names = job.sheets()
    told = job.do('chart', sheet='月报', kind='column', x='部门', y=['1月-实际:sum'], title='各部门一月')
    check('a chart from the report', 'REFUSED' not in told and '150' in told, told)
    check('the plain list is made only once', sum('明细' in n for n in job.sheets()) == 1, (names, job.sheets()))
    told = job.do('filter', sheet='月报', where=['部门=技术部'], to='技术')
    check('rows under a merged name are found', alike(job.cells('技术', 'A2:F3'), [['技术部', '笔记本', 80, 90, 85, 80], ['技术部', '键盘', 20, 18, 22, 25]]), told)
    told = job.do('read', sheet='月报', where=['部门=市场部'])
    check('reading gives the rows of the report with their numbers', '5 | 市场部' in told and '6 | 市场部 | 显示器' in told, told)
    told = job.do('query', sql='select 产品, sum("1月-实际") as 一月 from 月报 group by 产品 order by 一月 desc', to='问')
    check('a question over the report', alike(job.cells('问', 'A2:B4'), [['笔记本', 185], ['显示器', 55], ['键盘', 18]]), told)
    told = job.do('unpivot', sheet='月报', names=['月份', '指标'], value='金额', to='竖')
    rows = job.cells('竖')
    check('columns to rows', len(rows) == 17 and rows[0] == ['部门', '产品', '月份', '指标', '金额'] and sum(r[4] for r in rows[1:]) == 1048, told)
    told = job.do('spread', sheet='竖', rows=['部门', '指标'], cols='月份', value='金额', to='横')
    check('and back, with a word about cells that were added up', job.cells('横')[1] == ['市场部', '计划', 150, 160] and '8 cells hold more' in told, (told, job.cells('横')))
    for op, args in (('sort', dict(by=['1月-实际'])), ('delete', dict(where=['部门=市场部'])), ('filter', dict(where=['部门=市场部'], in_place=True))):
        told = job.do(op, sheet='月报', **args)
        check(f'{op} would tear the report apart and is refused', told.startswith('REFUSED') and job.cells('月报') == before, told)


def odd(job):
    """Months as days in the header, the unit apart from the table, texts among the numbers, levels, a pivot of a report."""
    job.do('new', sheet='预算')
    job.do('write', at='A1', rows=[['单位：万元']])
    job.do('write', at='A3', rows=[['部门', '2026-01-01', '2026-02-01'], ['甲', 5, 6], ['乙', 7, 8], ['丙', 1, 2]])
    job.do('write', cells={'B3': 46023, 'C3': 46054}, overwrite=True)
    job.do('format', range='B3:C3', number='m"月"')
    told = job.do('look', sheet='预算')
    check('months in the header have their name, and the unit is found', '- 1月:' in told and '- 2月:' in told and 'in 万元' in told, told)
    told = job.do('unpivot', sheet='预算', to='竖')
    check('they become rows', alike(job.cells('竖')[:3], [['部门', '期间', '数值'], ['甲', '1月', 5], ['甲', '2月', 6]]), (told, job.cells('竖')[:3]))
    job.do('write', new_sheet='杂', rows=[['部门', '额', '月份']] + [['甲', i, '2025年12月'] for i in range(1, 30)] + [['乙', '待定', '2026年1月'], ['乙', 50, '2026年1月']])
    told = job.do('summary', sheet='杂', rows=['月份'], values=['额:sum'], growth=True, to='杂汇')
    check('a text among the numbers is told with its cell', 'B31 (待定)' in told, told)
    rows = job.cells('杂汇')
    check('January is compared with December', [r[1] for r in rows[1:3]] == [435, 50] and near(rows[2][2], 50 / 435 - 1) and not rows[1][2], rows)
    told = job.do('summary', sheet='杂', rows=['部门'], values=['额:sum'], sharee=True)
    check('a misspelt option is refused with the right one', told.startswith('REFUSED') and '"share"' in told, told)
    job.do('write', new_sheet='利润表', rows=[['项目', '本期'], ['一、营业收入', 11], ['其中：主营业务', 5], ['其他业务', 6], ['二、费用', 3], ['房租', 3]])
    told = job.do('look', sheet='利润表')
    check('a statement with levels is told', 'counts them twice' in told, told)
    job.do('write', new_sheet='两层', rows=[['部门', '1月', '', '2月', ''], ['', '计划', '实际', '计划', '实际'], ['甲', 1, 2, 3, 4], ['乙', 5, 6, 7, 8], ['合计', 6, 8, 10, 12]])
    told = job.do('pivot', sheet='两层', rows=['部门'], values=['1月-实际:sum'], to='透视')
    check('a pivot table from two header rows', 'REFUSED' not in told and 8 in [v for r in job.cells('透视') for v in r], told)
    told = job.do('analyze', sheet='两层', values=['1月-实际'], by=['部门'])
    check('an analysis of it', 'REFUSED' not in told and '8' in told, told)
    told = job.do('join', sheet='两层', on='部门', to='并', **{'with': '预算'})
    check('a join of two reports', job.cells('并')[1][:7] == ['甲', 1, 2, 3, 4, 5, 6], (told, job.cells('并')))
    told = job.do('check')
    check('no formula errors in the whole workbook', 'No formula errors' in told, told)


def several(job):
    """5,000 orders and their customers: questions over both, ranks, last year, shares, parts."""
    import office_data as d
    import tables
    _, truth = d.sales(5000, dirty=False)
    job.csv('订单.csv', [d.HEADER] + truth)
    job.csv('客户.csv', d.CUSTOMERS)
    for name in ('订单', '客户'):
        told = job.do('import', path=f'桌面\\{name}.csv')
        assert 'REFUSED' not in told, told
    day, area, product = 1, 2, 3
    code, amount = d.HEADER.index('客户编号'), d.HEADER.index('销售额')
    print('  columns:', d.HEADER, d.CUSTOMERS[0], flush=True)
    level = {r[d.CUSTOMERS[0].index('客户编号')]: r[d.CUSTOMERS[0].index('等级')] for r in d.CUSTOMERS[1:]}
    right = defaultdict(float)
    for r in truth:
        right[level.get(r[code]), r[product]] += r[amount]
    told = job.do('query', to='等级产品', sql='''with s as (select k.等级 as 等级, o.产品 as 产品, sum(o.销售额) as 额 from 订单 o left join 客户 k on o.客户编号=k.客户编号 group by 1,2)
        select 等级, 产品, 额, rank() over (partition by 等级 order by 额 desc) as 排名, 额/sum(额) over (partition by 等级) as 占比 from s order by 等级, 排名''')
    rows = job.cells('等级产品')[1:]
    check('a join of two tables with ranks and shares', len(rows) == len(right) and all(near(r[2], right[r[0], r[1]]) for r in rows), (told, rows[:3]))
    whole = defaultdict(float)
    for (a, _), v in right.items():
        whole[a] += v
    check('shares inside each group', all(abs(r[4] - right[r[0], r[1]] / whole[r[0]]) < 1e-9 for r in rows), rows[:3])
    sums = defaultdict(float)
    for r in truth:
        sums[r[area], r[product]] += r[amount]
    told = job.do('summary', sheet='订单', rows=['地区', '产品'], values=['销售额:sum'], top=2, per='地区', share=True, to='前二')
    best = []
    for a in sorted({k[0] for k in sums}, key=tables.natural_text):
        best += [[a, p, v] for (x, p), v in sorted(sums.items(), key=lambda kv: -kv[1]) if x == a][:2]
    total = sum(r[amount] for r in truth)
    got = job.cells('前二')[1:1 + len(best)]
    check('the first two products of every region', alike([r[:3] for r in got], best), (told, got[:4], best[:4]))
    check('their share is one of everything', all(abs(r[3] - r[2] / total) < 1e-9 for r in got) and 'smaller groups are not shown' in told, (told, got[:2]))
    told = job.do('summary', sheet='订单', rows=['地区', '产品'], values=['销售额:sum'], top=2, to='不清楚')
    check('"top" that could mean two things is asked back', told.startswith('REFUSED') and '"per"' in told and '不清楚' not in job.sheets(), told)
    months = defaultdict(float)
    for r in truth:
        n = r[day] if isinstance(r[day], (int, float)) else tables.to_date(r[day])
        months[tables.moment(n).strftime('%Y-%m')] += r[amount]
    told = job.do('summary', sheet='订单', rows=['日期:month'], values=['销售额:sum'], growth=True, running=True, to='月')
    rows, keys = job.cells('月')[1:1 + len(months)], sorted(months)
    good, run = True, 0
    for i, r in enumerate(rows):
        run += months[keys[i]]
        good &= near(r[1], months[keys[i]]) and near(r[3], run) and (i == 0 and not r[2] or i > 0 and near(r[2], months[keys[i]] / months[keys[i - 1]] - 1))
    check('change from month to month and running sum', good, (told, rows[:3]))
    told = job.do('summary', sheet='订单', rows=['日期:month'], values=['销售额:sum'], yoy=True, to='同')
    if len({k[:4] for k in months}) > 1:
        rows = job.cells('同')[1:1 + len(months)]
        check('against the same month a year before', all((near(r[2], months[k] / months[f'{int(k[:4]) - 1}{k[4:]}'] - 1) if f'{int(k[:4]) - 1}{k[4:]}' in months
                                                          else not r[2]) for k, r in zip(keys, rows)), (told, rows[-2:]))
    else:
        check('no year before is said, not left empty', told.startswith('REFUSED') and '同' not in job.sheets(), told)
    before = job.sheets()
    told = job.do('split', sheet='订单', by='地区', into='files', to='桌面\\各地区', name='{地区}-订单')
    files = sorted((job.out / '各地区').glob('*.xlsx'))
    count = defaultdict(int)
    for r in truth:
        count[r[area]] += 1
    check('one file for each region with all rows', {p.stem.split('-')[0] for p in files} == set(count) and all(f'{a}-订单.xlsx {n:,}' in told for a, n in count.items()), told)
    told = job.do('combine', folder='桌面\\各地区', to='又合起来')
    rows = job.cells('又合起来')
    check('the files together are the orders again', len(rows) == len(truth) + 1 and near(sum(r[amount + 1] for r in rows[1:]), total), told)
    job.do('undo')
    check('undo takes the files away', job.do('undo').startswith('Undone') and not list((job.out / '各地区').glob('*.xlsx')) and job.sheets() == before,
          (job.sheets(), before, list((job.out / '各地区').glob('*'))))
    told = job.do('split', sheet='订单', by='产品', where=['地区=华东'], columns=['日期', '产品', '销售额'])
    want = {k[1]: v for k, v in sums.items() if k[0] == '华东'}
    check('a sheet for each product, with a condition', all(near(sum(r[2] for r in job.cells(p)[1:]), v) for p, v in want.items()), told)


def forms(job):
    """An expense form with a title, words with a place beside them, a table with formulas and a total."""
    job.do('new', sheet='报销单')
    job.do('write', cells={'A1': '费用报销单', 'A2': '部门：', 'C2': '姓名', 'E2': '日期：____', 'A3': '说明：{{事由}}（{{月份}}）', 'A5': '序号', 'B5': '日期',
                           'C5': '项目', 'D5': '数量', 'E5': '单价', 'F5': '金额', 'F6': '=D6*E6', 'F7': '=D7*E7', 'F8': '=D8*E8', 'A9': '合计',
                           'F9': '=SUM(F6:F8)', 'D9': '=SUM(D6:D8)', 'A11': '审批：'})
    for area in ('A1:F1', 'A3:F3'):
        job.do('format', range=area, merge=True)
    told = job.do('save', path='桌面\\报销模板.xlsx')
    assert 'REFUSED' not in told, told
    blank = job.cells('报销单', 'A1:F11', True)
    rows = [['日期', '项目', '数量', '单价', '备注']] + [[f'2026-03-{i:02}', f'车费{i}', i, 12.5, '无'] for i in range(1, 8)]
    job.do('write', new_sheet='明细', rows=rows)
    values = {'部门': '市场部', '姓名': '张三', '日期': '2026-03-31', '事由': '出差', '月份': '3月'}
    told = job.do('form', sheet='报销单', values={k: v for k, v in values.items() if k != '日期'} | {'E2': '日期：2026-03-31'}, **{'from': '明细', 'to': '张三报销'})
    check('a cell that is filled is not written over', told.startswith('REFUSED') and '张三报销' not in job.sheets(), told)
    values.pop('日期')
    told = job.do('form', sheet='报销单', values=values, **{'from': '明细', 'to': '张三报销'})
    page = job.cells('张三报销', 'A1:F15')
    total = sum(i * 12.5 for i in range(1, 8))
    check('words beside their places', page[1][1] == '市场部' and page[1][3] == '张三' and page[2][0] == '说明：出差（3月）', (told, page[:3]))
    check('seven rows in a form with room for three', [r[0] for r in page[5:12]] == list(range(1, 8)) and [r[3] for r in page[5:12]] == list(range(1, 8)), page[5:13])
    check('formulas go on and the total takes all rows', near(page[12][5], total) and page[12][3] == 28 and all(near(r[5], r[3] * 12.5) for r in page[5:12]), page[5:14])
    check('what the form has no place for is told', '备注' in told and 'NOT on the form' in told, told)
    check('the empty form is unchanged', job.cells('报销单', 'A1:F11', True) == blank)
    told = job.do('form', sheet='报销单', values={'部门': '甲', '工号': 5}, to='缺')
    check('a word that is not on the form stops it before anything is written', told.startswith('REFUSED') and '工号' in told and '缺' not in job.sheets(), told)
    told = job.do('form', path='桌面\\报销模板.xlsx', to='桌面\\李四报销.xlsx', values=dict(values, 姓名='李四'), rows=[{'日期': '2026-03-02', '项目': '餐费', '数量': 2, '单价': 30}])
    made = job.out / '李四报销.xlsx'
    page = job.cells('报销单', 'A1:F11')
    check('a form from a file becomes a new file', made.exists() and page[1][3] == '李四' and page[8][5] == 60 and page[5][1] == 46083, (told, page))
    job.do('undo')
    check('undo removes the new file and keeps the form', not made.exists() and (job.out / '报销模板.xlsx').exists(), list(job.out.glob('*')))
    job.do('new', sheet='工资条')
    job.do('write', cells={'A1': '工资条', 'A2': '姓名', 'C2': '部门', 'A3': '基本工资', 'C3': '奖金', 'A4': '实发', 'B4': '=B3+D3'})
    job.do('write', new_sheet='名单', rows=[['姓名', '部门', '基本工资', '奖金']] + [[f'员工{i}', '技术', 5000 + i, 100 * i] for i in range(1, 6)])
    told = job.do('form', sheet='工资条', each=True, **{'from': '名单'})
    check('one form for each person', all(near(job.cells(f'员工{i}', 'B4')[0][0], 5000 + i + 100 * i) and job.cells(f'员工{i}', 'B2')[0][0] == f'员工{i}'
                                       for i in range(1, 6)), told)


def large(job):
    """60,000 orders: how long the usual steps take."""
    import office_data as d
    _, truth = d.sales(60_000, dirty=False)
    job.csv('订单.csv', [d.HEADER] + truth)
    job.csv('客户.csv', d.CUSTOMERS)
    amount, area = d.HEADER.index('销售额'), 2
    took = {}

    def timed(op, **args):
        start = time.time()
        told = job.do(op, **args)
        took[op] = round(time.time() - start, 1)
        return told
    job.do('import', path='桌面\\客户.csv')
    told = timed('import', path='桌面\\订单.csv')
    check('60,000 rows are read in', '60,00' in told and 'REFUSED' not in told, told)
    told = timed('query', to='地区', sql='select 地区, count(*) 笔数, sum(销售额) 额 from 订单 o join 客户 k on o.客户编号=k.客户编号 group by 地区 order by 地区')
    known = {r[d.CUSTOMERS[0].index('客户编号')] for r in d.CUSTOMERS[1:]}
    right = defaultdict(float)
    for r in truth:
        if r[d.HEADER.index('客户编号')] in known:
            right[r[area]] += r[amount]
    check('a question over two tables', {r[0] for r in job.cells('地区')[1:]} == set(right) and all(near(r[2], right[r[0]]) for r in job.cells('地区')[1:]), told)
    told = timed('summary', sheet='订单', rows=['地区'], values=['销售额:sum'], to='汇总')
    right = d.by(truth, area)
    check('a summary', all(near(r[1], right[r[0]]) for r in job.cells('汇总')[1:1 + len(right)]), told)
    print('  seconds:', took, flush=True)
    check('each step stays under 45 s', max(took.values()) < 45, took)


SCENARIOS = {f.__name__: f for f in (report, odd, several, forms, large)}


def main(scenarios, file):
    if len(sys.argv) > 1:
        ROOT.mkdir(exist_ok=True)
        job = Job(sys.argv[1])
        try:
            scenarios[sys.argv[1]](job)
        finally:
            job.end()
        sys.exit(not all(results))
    ROOT.mkdir(exist_ok=True)
    start = time.time()
    running = {n: subprocess.Popen([sys.executable, '-B', file, n], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding='utf-8',
                                   env={**os.environ, 'PYTHONIOENCODING': 'utf-8'}) for n in scenarios}
    texts = {n: p.communicate(timeout=300)[0] for n, p in running.items()}
    for name, text in texts.items():
        print(f'== {name}\n{text}')
    good, bad = (sum(t.count(f'{w} ') for t in texts.values()) for w in ('PASS', 'FAIL'))
    print(f'{good} of {good + bad} right in {time.time() - start:.0f} s')
    failed = bad or any(p.returncode for p in running.values())
    if not failed:
        shutil.rmtree(ROOT, ignore_errors=True)
    sys.exit(bool(failed))


if __name__ == '__main__':
    main(SCENARIOS, __file__)
