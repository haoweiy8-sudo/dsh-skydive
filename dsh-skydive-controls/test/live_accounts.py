"""Books in the real Excel: accounts, names, plan and actual, reasons, forecast, odd rows. Every number against a separate calculation.

Run: python -B test/live_accounts.py            all scenarios side by side
     python -B test/live_accounts.py bank       one of them
"""
from collections import defaultdict
from datetime import date, timedelta
import random

import live_reshape
from live_reshape import alike, check, near


def bank(job):
    """A bank statement with money in and out against books that turn the sign, with splits, late entries and mistakes."""
    r, day = random.Random(4), date(2026, 3, 1)
    firms = ['华为技术有限公司', '宏达商贸有限公司', '东方明珠股份有限公司', '嘉禾食品有限公司', '瑞丰物流有限公司']
    bank_rows, books, right = [], [], defaultdict(int)
    for i in range(120):
        cents, when, firm = r.randrange(10000, 9000000), day + timedelta(days=r.randrange(27)), firms[i % 5]
        come = i % 3 != 0
        bank_rows.append([when.isoformat(), firm, cents / 100 if come else '', '' if come else cents / 100])
        sign = 1 if come else -1
        if i < 100:
            books.append([(when + timedelta(days=r.randrange(4))).isoformat(), firm.replace('有限公司', '').replace('股份', '股份公司'), sign * cents / 100])
            right['一致'] += 1
        elif i < 110:
            a = r.randrange(1000, cents - 1000)
            books += [[when.isoformat(), firm, sign * a / 100], [(when + timedelta(days=1)).isoformat(), firm, sign * (cents - a) / 100]]
            right['一致'] += 1
        else:
            right['只在银行'] += 1
    books.append(['2026-03-15', '王五', 123.45])
    books.append(['2026-03-16', '赵六', -67.89])
    job.do('new')
    job.do('write', new_sheet='银行', rows=[['交易日期', '对方户名', '收入', '支出'], *bank_rows])
    job.do('write', new_sheet='账簿', rows=[['日期', '往来单位', '金额'], *books])
    told = job.do('reconcile', sheet='银行', **{'with': '账簿'})
    rows = job.cells('对账结果')
    head = rows[0]
    state = {r[0]: r[1] for r in rows[1:]}
    count = defaultdict(int)
    for s in state.values():
        count[s] += 1
    check('every entry gets the right answer', dict(count) == {**right, '只在账簿': 2}, (dict(count), dict(right), told))
    for name, side in (('银行', bank_rows), ('账簿', books)):
        at = head.index(f'{name}·行号')
        lines = sorted(r[at] for r in rows[1:] if r[at] is not None)
        check(f'every row of {name} stands there exactly once', lines == list(range(2, len(side) + 2)), lines[:20])
    sums = job.cells('对账结果-汇总')
    total = sum((r[2] or 0) - (r[3] or 0) for r in bank_rows), sum(r[2] for r in books)
    check('the balance adds up to both accounts', near(round(sums[-1][2], 2), round(total[0], 2)) and near(round(sums[-1][4], 2), round(total[1], 2)), (sums, total))
    check('the balance is made of formulas', 'SUMIFS' in str(job.cells('对账结果-汇总', 'C2', True)))
    check('the answer names what is missing', '王五' in told and '赵六' in told and '11' not in told.split('一致')[0], told)
    turned = [[a, b, -c] for a, b, c in books]
    job.do('write', new_sheet='对方账', rows=[['日期', '往来单位', '金额'], *turned])
    job.do('write', new_sheet='晚', rows=[['日期', '往来单位', '金额'], ['2026-03-20', '甲公司', 500], ['2026-03-02', '乙公司', 700.5]])
    job.do('write', new_sheet='早', rows=[['日期', '往来单位', '金额'], ['2026-03-02', '甲公司', 500], ['2026-03-04', '乙公司', 700.5]])
    job.do('reconcile', sheet='晚', to='日期', **{'with': '早'})
    got = [r[1] for r in job.cells('日期')[1:]]
    check('the same amount 18 days later does not count, 2 days later it does', sorted(got) == ['一致', '只在早', '只在晚'], job.cells('日期'))
    told = job.do('reconcile', sheet='银行', to='反向', **{'with': '对方账'})
    check('an account with the opposite sign is recognised and told', 'opposite sign' in told and '110 against 120' in told, told)
    names = job.sheets()
    job.do('undo')
    check('undo takes the sheets away again', len(job.sheets()) == len(names) - 2, job.sheets())


def invoices(job):
    """By number, with one wrong amount, one double number and codes that are text on one side."""
    job.do('new')
    job.do('write', new_sheet='系统', rows=[['订单号', '客户', '金额', '日期']] + [[f'D{i:04d}', f'客户{i % 9}', 100 + i * 7.5, '2026-03-05'] for i in range(1, 61)])
    other = [[f'd{i:04d} ' if i % 4 else f'D{i:04d}', 100 + i * 7.5 + (10 if i == 17 else 0), '2026-03-20'] for i in range(1, 61) if i != 30]
    job.do('write', new_sheet='供应商', rows=[['单号', '应付金额', '开票日期'], *other])
    told = job.do('reconcile', sheet='系统', **{'with': '供应商'})
    rows = job.cells('对账结果')
    off = [r for r in rows[1:] if r[1] == '金额不符']
    check('numbers find each other in any spelling', sum(r[1] == '一致' for r in rows[1:]) == 58, told)
    check('the wrong amount is found', len(off) == 1 and near(off[0][rows[0].index('差额')], -10), (off, told))
    check('the missing one is told', 'D0030' in told or 'd0030' in told, told)
    check('REFUSED without a second table', 'REFUSED' in job.do('reconcile', sheet='系统'))


def names(job):
    job.do('new')
    job.do('write', new_sheet='订单', rows=[['客户', '金额'], ['华为技术', 10], ['宏达商贸（上海）有限公司', 20], ['小米', 30], ['格力电器', 40], ['华为技术', 5], ['不存在的店', 6]])
    job.do('write', new_sheet='档案', rows=[['公司名称', '等级'], ['华为技术有限公司', 'A'], ['宏达商贸(上海)', 'B'], ['小米科技有限公司', 'C'], ['格力电器', 'D']])
    told = job.do('match', sheet='订单', on='客户', right_on='公司名称', **{'with': '档案'})
    got = {r[0]: r[4] for r in job.cells('名称对照')[1:]}
    check('certain, likely and missing are kept apart', got == {'华为技术': '同一家', '宏达商贸（上海）有限公司': '同一家', '小米': '请核对', '格力电器': '相同', '不存在的店': '没有找到'}, (got, told))
    told = job.do('join', sheet='订单', on='客户', right_on='公司名称', take=['等级'], fuzzy=True, to='带等级', **{'with': '档案'})
    check('only certain names are joined', [r[-1] for r in job.cells('带等级')[1:]] == ['A', 'B', None, 'D', 'A', None] and 'NOT joined' in told and '小米' in told, (job.cells('带等级'), told))
    job.do('write', new_sheet='名单', rows=[['单位', '人数'], ['宏达公司', 1], ['宏达有限公司', 2], ['宏达公司', 3], ['小米', 4], ['小米科技', 5]])
    told = job.do('match', sheet='名单', on='单位', apply=True)
    copy = job.cells('名单-统一名称')
    check('one spelling in a copy, only for the certain ones', [r[0] for r in copy[1:]] == ['宏达公司'] * 3 + ['小米', '小米科技'] and copy[2][2] == '宏达有限公司', (copy, told))
    check('the list itself is unchanged', [r[0] for r in job.cells('名单')[1:]] == ['宏达公司', '宏达有限公司', '宏达公司', '小米', '小米科技'])
    check('the uncertain ones are to be named to the user', 'NOT certain' in told, told)
    told = job.do('replace', sheet='名单', columns=['单位'], find='宏达公司', **{'with': '宏达有限公司'})
    check('certain names go together without a word', 'only similar' not in told, told)
    told = job.do('replace', sheet='名单', columns=['单位'], find='小米', **{'with': '小米科技'})
    check('a longer name does not grow twice', [r[0] for r in job.cells('名单')[1:]] == ['宏达有限公司'] * 3 + ['小米科技'] * 2 and 'in 1 cells' in told, (job.cells('名单'), told))
    check('uncertain names put together: the user must be told', 'only similar' in told and 'tell the user' in told, told)


def plan(job):
    job.do('new')
    actual = [['日期', '部门', '科目', '金额']]
    truth = defaultdict(float)
    r = random.Random(2)
    for i in range(200):
        dep, what, v = ('市场部', '技术部', '行政部')[i % 3], ('差旅费', '办公费')[i % 2], r.randrange(100, 9000)
        actual.append([f'2026-0{1 + i % 3}-{1 + i % 28:02d}', dep, what, v])
        truth[dep] += v
    job.do('write', new_sheet='实际支出', rows=actual)
    budget = {'市场部': 100000, '技术部': round(truth['技术部'] * 1.02), '财务部': 5000}
    job.do('write', new_sheet='预算表', rows=[['部门', '预算金额'], *map(list, budget.items())])
    told = job.do('budget', sheet='实际支出', rows=['部门'], plan='预算金额', actual='金额', good='less', **{'with': '预算表'})
    rows = {x[0]: x for x in job.cells('预算对比')[1:]}
    check('plan and actual of every department', all(near(rows[k][1] or 0, budget.get(k, 0)) and near(rows[k][2] or 0, truth.get(k, 0)) for k in {*budget, *truth}), (rows, told))
    check('the verdicts', rows['技术部'][5] == '正常' and rows['财务部'][5] == '没有发生' and rows['行政部'][5] == '没有预算'
          and rows['市场部'][5] == (f'超支 {truth["市场部"] / 100000 - 1:.1%}' if truth['市场部'] > 110000 else rows['市场部'][5]), rows)
    check('the totals', near(rows['合计'][1], sum(budget.values())) and near(rows['合计'][2], sum(truth.values())), rows['合计'])
    job.do('write', new_sheet='月度', rows=[['月份', '预算', '实际'], ['1月', 100, 95], ['2月', 100, 130], ['3月', 0, 5]])
    told = job.do('budget', sheet='月度', rows=['月份'], to='月度对比')
    check('plan and actual in one table', [x[-1] for x in job.cells('月度对比')[1:4]] == ['正常', '超额 30.0%', '没有预算'], (job.cells('月度对比'), told))


def why(job):
    r = random.Random(6)
    rows, truth, q = [['日期', '地区', '产品', '数量', '销售额']], defaultdict(float), 0
    for i in range(400):
        month, area, item, n = 1 + i % 3, '华东 华南 华北'.split()[r.randrange(3)], '甲 乙 丙'.split()[r.randrange(3)], r.randrange(1, 20)
        price = {'甲': 100, '乙': 250, '丙': 40}[item] * (1.1 if month == 3 else 1) * (.5 if month == 3 and area == '华南' else 1)
        rows.append([f'2026-0{month}-{1 + r.randrange(28):02d}', area, item, n, round(n * price, 2)])
        truth[month, area] += round(n * price, 2)
    job.do('new')
    job.do('write', new_sheet='销售', rows=rows)
    told = job.do('reasons', sheet='销售', value='销售额', by=['地区', '产品'], quantity='数量', **{'from': '2026-02', 'until': '3月'})
    got = job.cells('变化原因')
    change = sum(truth[3, a] - truth[2, a] for a in ('华东', '华南', '华北'))
    areas = {x[1]: x[4] for x in got[1:] if x[0] == '地区'}
    check('the parts by area are right', all(near(round(areas[a], 2), round(truth[3, a] - truth[2, a], 2)) for a in areas) and len(areas) == 3, (areas, told))
    for name in ('地区', '产品', '数量和价格'):
        check(f'the parts by {name} add up to the change', near(round(sum(x[4] for x in got[1:] if x[0] == name), 2), round(change, 2)), (name, change, told))
    check('the headline figure', f'{abs(round(change, 2)):,}'.rstrip('0').rstrip('.') in told, (change, told))
    check('an unknown period is refused', 'REFUSED' in job.do('reasons', sheet='销售', value='销售额', **{'from': '2026-02', 'until': '2026-07'}))


def future(job):
    """Three years of months with a season, the last month cut off in its middle."""
    import math
    r, rows, true = random.Random(9), [['日期', '销售额']], []
    for i in range(39):
        y, m = 2023 + i // 12, i % 12 + 1
        level = (1000 + 25 * i) * (1 + .25 * math.sin(i / 12 * 6.283))
        true.append(level)
        if i < 36:
            parts = [level / 4 + r.gauss(0, 8) for _ in range(4)]
            rows += [[f'{y}-{m:02d}-{d:02d}', round(v, 2)] for d, v in zip((3, 12, 20, 28), parts)]
    rows.append(['2026-01-04', 260.5])
    job.do('new')
    job.do('write', new_sheet='销售', rows=rows)
    told = job.do('forecast', sheet='销售', value='销售额', date='日期:month', periods=3)
    got = job.cells('预测', 'A1:E40')
    ahead = [x for x in got[1:] if x[2] is not None]
    check('a month that is not over is left out and told', got[36][0] == '2025-12' and 'not complete' in told and ahead[0][0] == '2026-01', (ahead, told))
    check('the next three months are close to what comes', len(ahead) == 3 and all(abs(x[2] / t - 1) < .08 for x, t in zip(ahead, true[36:])), (ahead, true[36:]))
    check('low, middle and high in order', all(x[3] < x[2] < x[4] for x in ahead), ahead)
    check('REFUSED with three months only', 'REFUSED' in job.do('forecast', sheet='销售', value='销售额', date='日期:quarter', where=['日期>=2025-06-01']))
    job.do('write', new_sheet='竖', rows=[['月份', '额']] + [[f'{m}月', 100 + 10 * m] for m in range(1, 11)])
    told = job.do('forecast', sheet='竖', value='额', to='预测二')
    got = job.cells('预测二', 'A12:C14')
    check('months written as words', [x[0] for x in got] == ['11月', '12月', '次年1月'] and all(abs(x[2] - t) < 12 for x, t in zip(got, (210, 220, 230))), (got, told))


def odd_rows(job):
    r = random.Random(7)
    rows = [[f'P{i:04d}', f'2026-0{1 + i // 40}-{1 + i % 28:02d}', f'员工{r.randrange(25)}', round(r.uniform(60, 900), 2)] for i in range(200)]
    rows[50][3], rows[120][0] = 88000, 'P0119'
    rows[70][3] = -300
    rows.append(['P0200', rows[10][1], rows[10][2], rows[10][3]])
    job.do('new')
    job.do('write', new_sheet='报销', rows=[['单号', '日期', '员工姓名', '金额'], *rows])
    told = job.do('anomalies', sheet='报销')
    got = {(int(x[0]), x[1]) for x in job.cells('可疑记录')[1:]}
    check('all planted ones are found on their row', {(52, '数值异常'), (72, '符号异常'), (122, '编号重复'), (202, '疑似重复'), (123, '编号断开')} <= got, (sorted(got), told))
    check('few others are named', len(got) <= 9, sorted(got))


if __name__ == '__main__':
    live_reshape.main({f.__name__: f for f in (bank, invoices, names, plan, why, future, odd_rows)}, __file__)
