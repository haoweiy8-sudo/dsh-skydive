"""Thirty tasks of an office, done in the real Excel, Word and PowerPoint, every figure against a separate calculation.

A task ends in one of three ways: right, wrong but the answer says that something is unsure, or wrong and not a word about it.
The last one must never happen. No model is called: this measures the tools, not how a model uses them.
Run: python -B test/live_acceptance.py            all four parts side by side
     python -B test/live_acceptance.py trade      one of them
"""
from collections import defaultdict
from datetime import date, timedelta
import random
import re
import statistics

import live_reshape
from live_reshape import near

WARNING = re.compile(r'REFUSED|NOTE|Tell the user|tell the user|unsure|WRONG|Correct this|请核对')


def task(number, what, good, told, more=''):
    """One of the thirty. A FAIL says whether the answer had a warning."""
    state = 'right' if good else 'wrong, but told' if WARNING.search(str(told)) else 'SILENT'
    live_reshape.check(f'task {number:2} {what}' + ('' if good else f' [{state}]'), good, (told, more))


def lines(job, sheet):
    return [r for r in job.cells(sheet)[1:] if any(v is not None for v in r)]


def group(rows, key, value=lambda r: 1):
    out = defaultdict(float)
    for r in rows:
        out[key(r)] += value(r)
    return dict(out)


def same(got, want):
    return set(got) == set(want) and all(near(round(got[k] or 0, 4), round(want[k], 4)) for k in want)


def trade(job):
    """Tasks 1-8: an order list as it comes, with spaces, texts, double rows and three kinds of dates."""
    r = random.Random(2026)
    areas, goods, firms = '华东 华南 华北 西南'.split(), {'打印机': (1899, 1320), '投影仪': (3299, 2410), '碎纸机': (459, 280), '白板': (238.5, 121)}, [f'客户{i:02}' for i in range(1, 41)]
    clean = []
    for i in range(700):
        day, item, n = date(2026, 1, 1) + timedelta(days=r.randrange(181)), r.choice(list(goods)), r.randint(1, 30)
        price = round(goods[item][0] * r.choice((1, 1, .95, .9)), 2)
        clean.append((f'DD{i + 1:05}', day, r.choice(areas), r.choice(firms), item, n, round(price * n, 2), round(goods[item][1] * n, 2)))
    raw = []
    for i, (no, day, area, firm, item, n, money, cost) in enumerate(clean):
        when = (day.isoformat(), f'{day.year}/{day.month}/{day.day}', f'{day.year}年{day.month}月{day.day}日')[i % 3]
        raw.append([no, when, area + (' ' if i % 11 == 0 else ''), firm, item, f'{n} ' if i % 17 == 0 else n, f'¥{money:,.2f}' if i % 13 == 0 else money, cost])
        if i % 50 == 7:
            raw.append(list(raw[-1]))
    job.csv('订单.csv', [['订单号', '日期', '地区', '客户', '产品', '数量', '销售额', '成本'], *raw])
    job.do('import', path='桌面\\订单.csv')
    told = job.do('clean', sheet='订单', key='订单号')
    tidy = next((s for s in job.sheets() if s != '订单' and '清' in s or '整理' in s), job.sheets()[-1])
    rows = lines(job, tidy)
    task(1, 'clean an order list with double rows and texts for numbers', len(rows) == 700 and near(round(sum(x[6] for x in rows), 2), round(sum(x[6] for x in clean), 2)) and {x[2] for x in rows} == set(areas)
         and all(isinstance(x[1], float) for x in rows), told, (tidy, len(rows)))
    told = job.do('summary', sheet=tidy, rows=['日期:month'], cols=['地区'], values=['销售额:sum'], to='月区')
    got, head = lines(job, '月区'), job.cells('月区')[0]
    want = group(clean, lambda x: (x[1].strftime('%Y-%m'), x[2]), lambda x: x[6])
    cells = {(x[0], h): v for x in got for h, v in zip(head, x) if h in areas and x[0] in {k[0] for k in want}}
    task(2, 'sales by month and region', same({k: v for k, v in cells.items() if v}, want), told, (head, got[:2]))
    told = job.do('summary', sheet=tidy, rows=['产品'], values=['销售额:sum', '成本:sum'], ratios={'毛利率': '=1-[成本]/[销售额]'}, to='毛利')
    sales, cost = group(clean, lambda x: x[4], lambda x: x[6]), group(clean, lambda x: x[4], lambda x: x[7])
    task(3, 'gross margin by product, from the totals', same({x[0]: x[3] for x in lines(job, '毛利') if x[0] in goods}, {k: 1 - cost[k] / sales[k] for k in goods}), told, lines(job, '毛利'))
    told = job.do('summary', sheet=tidy, rows=['地区', '客户'], values=['销售额:sum'], top=3, per='地区', to='前三')
    sums = group(clean, lambda x: (x[2], x[3]), lambda x: x[6])
    best = {k: v for a in areas for k, v in sorted(((k, v) for k, v in sums.items() if k[0] == a), key=lambda kv: -kv[1])[:3]}
    task(4, 'the three best customers of every region', same({(x[0], x[1]): x[2] for x in lines(job, '前三') if (x[0], x[1]) in sums}, best), told, lines(job, '前三'))
    told = job.do('summary', sheet=tidy, rows=['日期:month'], values=['销售额:sum'], growth=True, to='环比')
    months = group(clean, lambda x: x[1].strftime('%Y-%m'), lambda x: x[6])
    names = sorted(months)
    got = {x[0]: x[2] for x in lines(job, '环比') if x[0] in names[1:]}
    task(5, 'change from month to month', same(got, {b: months[b] / months[a] - 1 for a, b in zip(names, names[1:])}), told, got)
    told = job.do('query', to='八成', sql=f'''with s as (select 客户, sum(销售额) as 额 from "{tidy}" group by 客户), t as (select 客户, 额, sum(额) over (order by 额 desc, 客户) - 额 as 前面, sum(额) over () as 全部 from s)
        select 客户, 额 from t where 前面 < 0.8 * 全部 order by 额 desc''')
    whole, run, want = sum(x[6] for x in clean), 0, {}
    for k, v in sorted(group(clean, lambda x: x[3], lambda x: x[6]).items(), key=lambda kv: (-kv[1], kv[0])):
        if run >= .8 * whole:
            break
        want[k] = v
        run += v
    task(6, 'the customers that make 80 % of sales', same({x[0]: x[1] for x in lines(job, '八成')}, want), told, len(want))
    told = job.do('filter', sheet=tidy, where=['地区=华东|华南', '日期 介于 2026-02-01~2026-04-30', '销售额>=5000'], sort=['销售额 desc'], top=10, to='大单')
    want = sorted((x for x in clean if x[2] in ('华东', '华南') and date(2026, 2, 1) <= x[1] <= date(2026, 4, 30) and x[6] >= 5000), key=lambda x: -x[6])[:10]
    task(7, 'the ten largest orders under three conditions', [round(x[6], 2) for x in lines(job, '大单')] == [x[6] for x in want], told, [x[0] for x in want])
    told = job.do('summary', sheet=tidy, rows=['日期:quarter'], values=['客户:distinct', '销售额:avg', '销售额:median'], to='季度')
    got = [x[1:4] for x in lines(job, '季度')][:2]
    want = []
    for q in (0, 1):
        part = [x for x in clean if (x[1].month - 1) // 3 == q]
        want.append([len({x[3] for x in part}), statistics.fmean(x[6] for x in part), statistics.median(x[6] for x in part)])
    task(8, 'customers, average and median by quarter', len(got) == 2 and all(near(round(a, 4), round(b, 4)) for x, y in zip(got, want) for a, b in zip(x, y)), told, (got, want))


def money(job):
    """Tasks 9-16: accounts, names, budget, reasons, forecast, odd rows, two lists, monthly files."""
    r = random.Random(77)
    firms = ['北辰电子有限公司', '海川物流有限公司', '金穗粮油有限公司', '蓝桥软件有限公司']
    bank, books, want = [], [], defaultdict(int)
    for i in range(90):
        cents, day, firm = r.randrange(5000, 6000000), date(2026, 5, 1) + timedelta(days=r.randrange(26)), r.choice(firms)
        bank.append([day.isoformat(), firm, cents / 100, f'LS{i:04}'])
        if i % 15 == 4:
            want['只在银行'] += 1
        elif i % 15 == 9:
            a, b = cents // 3, cents // 5
            books += [[day.isoformat(), firm, a / 100], [day.isoformat(), firm, b / 100], [(day + timedelta(days=1)).isoformat(), firm, (cents - a - b) / 100]]
            want['一致'] += 1
        else:
            books.append([(day + timedelta(days=r.randrange(3))).isoformat(), firm, cents / 100])
            want['一致'] += 1
    books.append(['2026-05-11', '无此公司', 777.77])
    want['只在账簿'] = 1
    r.shuffle(books)
    job.do('new')
    job.do('write', new_sheet='银行', rows=[['日期', '对方', '金额', '流水号'], *bank])
    job.do('write', new_sheet='账簿', rows=[['日期', '往来单位', '金额'], *books])
    told = job.do('reconcile', sheet='银行', **{'with': '账簿'})
    state = {x[0]: x[1] for x in lines(job, '对账结果')}
    got = defaultdict(int)
    for v in state.values():
        got[v] += 1
    task(9, 'bank against books, with one payment booked in three parts', dict(got) == dict(want), told, (dict(got), dict(want)))
    job.do('write', new_sheet='回款', rows=[['客户', '金额'], ['北辰电子', 100], ['北辰电子有限公司', 50], ['海川物流公司', 70], ['蓝桥软件有限公司', 20], ['新客户店', 5]])
    job.do('write', new_sheet='客户档案', rows=[['公司名称', '经理'], *([f, f'经理{i}'] for i, f in enumerate(firms))])
    told = job.do('join', sheet='回款', on='客户', right_on='公司名称', take=['经理'], fuzzy=True, to='回款经理', **{'with': '客户档案'})
    got = [x[-1] for x in lines(job, '回款经理')]
    allowed = ['经理0', '经理0', '经理1', '经理3', None]
    task(10, 'managers for customers whose names are spelled differently', got == allowed or all(g in (a, None) for g, a in zip(got, allowed)) and all(g == a or n in told for g, a, n in zip(got, allowed, ('北辰电子', '北辰电子有限公司', '海川物流公司', '蓝桥软件有限公司', '新客户店'))), told, got)
    spent = [[f'2026-0{1 + i % 6}-1{i % 9}', r.choice(('研发部', '销售部', '人事部', '财务部')), r.randrange(200, 20000)] for i in range(160)]
    truth = group(spent, lambda x: x[1], lambda x: x[2])
    plan = {'研发部': round(truth['研发部'] / 1.25), '销售部': round(truth['销售部'] / 1.05), '人事部': round(truth['人事部'] / .7), '财务部': round(truth['财务部'] / 1.11)}
    job.do('write', new_sheet='支出', rows=[['日期', '部门', '金额'], *spent])
    job.do('write', new_sheet='年度预算', rows=[['部门', '预算'], *map(list, plan.items())])
    told = job.do('budget', sheet='支出', rows=['部门'], plan='预算', actual='金额', limit=10, good='less', **{'with': '年度预算'})
    got = {x[0]: x for x in lines(job, '预算对比')}
    over = {k for k in plan if truth[k] / plan[k] - 1 > .1}
    task(11, 'who is more than 10 % over the budget', all(near(got[k][1], plan[k]) and near(got[k][2], truth[k]) for k in plan) and {k for k in plan if '超支' in str(got[k][5])} == over == {'研发部', '财务部'}, told, got)
    sold = []
    for i in range(300):
        m, item, n = 4 + i % 2, r.choice('ABC'), r.randint(1, 12)
        sold.append([f'2026-0{m}-{r.randint(1, 28):02}', f'型号{item}', n, n * {'A': 120, 'B': 75, 'C': 310}[item] * (1 if m == 4 else {'A': 1.1, 'B': 1, 'C': .8}[item])])
    job.do('write', new_sheet='出货', rows=[['日期', '型号', '数量', '销售额'], *([*x[:3], round(x[3], 2)] for x in sold)])
    told = job.do('reasons', sheet='出货', value='销售额', by=['型号'], quantity='数量', to='原因', **{'from': '2026-04', 'until': '2026-05'})
    rows = lines(job, '原因')
    by = {k: group((x for x in sold if x[0][:7] == k), lambda x: x[1], lambda x: round(x[3], 2)) for k in ('2026-04', '2026-05')}
    want = {k: by['2026-05'][k] - by['2026-04'][k] for k in by['2026-05']}
    task(12, 'why sales changed, item by item', same({x[1]: round(x[4], 2) for x in rows if x[0] == '型号'}, {k: round(v, 2) for k, v in want.items()})
         and near(round(sum(x[4] for x in rows if x[0] == '数量和价格'), 2), round(sum(want.values()), 2)), told, rows)
    series = [[f'2025-{m:02}', 800 + 35 * m] for m in range(1, 13)]
    job.do('write', new_sheet='走势', rows=[['月份', '用量'], *series])
    told = job.do('forecast', sheet='走势', value='用量', date='月份:month', periods=3, to='预估')
    ahead = [x for x in lines(job, '预估') if len(x) > 2 and isinstance(x[2], (int, float))]
    task(13, 'the next three months of a steady rise', [str(x[0]) for x in ahead] == ['2026-01', '2026-02', '2026-03'] and all(abs(x[2] - t) / t < .02 for x, t in zip(ahead, (1255, 1290, 1325))), told, ahead)
    claims = [[f'BX{i:04}', f'2026-0{1 + i // 35}-{1 + i % 27:02}', f'员工{r.randrange(18)}', round(r.uniform(40, 700), 2)] for i in range(150)]
    claims[33][3], claims[90][0] = 52000, 'BX0089'
    claims.append(['BX0150', *claims[12][1:]])
    job.do('write', new_sheet='报销单据', rows=[['单号', '日期', '员工', '金额'], *claims])
    told = job.do('anomalies', sheet='报销单据')
    got = {(int(x[0]), x[1]) for x in lines(job, '可疑记录')}
    task(14, 'a typing mistake, a double number and a double claim among 151', {(35, '数值异常'), (92, '编号重复'), (152, '疑似重复')} <= got and len(got) <= 9, told, sorted(got))
    old = {f'SKU{i:03}': round(r.uniform(5, 900), 2) for i in range(120)}
    new = {k: v for k, v in old.items() if k not in ('SKU007', 'SKU070')} | {'SKU200': 12.5}
    raised = r.sample(sorted(set(new) & set(old)), 9)
    for k in raised:
        new[k] = round(new[k] * 1.07 + .01, 2)
    turned = list(new.items())
    r.shuffle(turned)
    job.do('write', new_sheet='旧价', rows=[['编码', '单价'], *map(list, old.items())])
    job.do('write', new_sheet='新价', rows=[['编码', '单价'], *map(list, turned)])
    told = job.do('compare', sheet='新价', on='编码', to='价差', **{'with': '旧价'})
    page = [' '.join(str(v) for v in x if v is not None) for x in lines(job, '价差')]
    named = {k for x in page for k in re.findall(r'SKU\d{3}', x)}
    task(15, 'what changed between two price lists', named == {*raised, 'SKU007', 'SKU070', 'SKU200'} and all(any(k in x and f'{new[k]:g}' in x for x in page) for k in raised), told, (sorted(named), page[:4]))
    total = {}
    for m in (1, 2, 3):
        rows = [[r.choice(('一店', '二店', '三店')), r.randrange(100, 5000)] for _ in range(40)]
        (job.out / '月报').mkdir(exist_ok=True)
        # in March someone has turned the two columns round
        job.csv(f'月报/{m}月.csv', [['门店', '营业额'], *rows] if m < 3 else [['营业额', '门店'], *([b, a] for a, b in rows)])
        for a, b in rows:
            total[a] = total.get(a, 0) + b
    told = job.do('combine', folder='桌面\\月报', to='季度合并')
    more = job.do('summary', sheet='季度合并', rows=['门店'], values=['营业额:sum'], to='门店合计')
    task(16, 'three monthly files, one with its columns turned round', same({x[0]: x[1] for x in lines(job, '门店合计') if x[0] in total}, total), told + more, lines(job, '门店合计'))


def paper(job):
    """Tasks 17-24: invoices, a photo of a table, forms, pay slips, a report with merged cells, files, a flow."""
    from PIL import Image, ImageDraw, ImageFont
    import sample_invoices as made
    folder = job.out / '票据'
    folder.mkdir()
    facts = {f'{n:02}.png': made.invoice(n + 30, seed='acceptance') for n in range(6)}
    for name, f in facts.items():
        made.draw(f, scale=.75).save(folder / name)
    told = job.do('invoices', folder='桌面\\票据')
    rows = {x[0]: x for x in lines(job, '发票清单')}
    wrong = [n for n, x in rows.items() if x[9] == '已核对' and (x[1] != facts[n]['number'] or not near(x[7], facts[n]['total'] / 100) or not near(x[6], facts[n]['tax'] / 100))]
    good = [n for n, x in rows.items() if x[9] == '已核对' and n not in wrong]
    task(17, f'six invoices as pictures, {len(good)} checked by themselves, the others marked', len(rows) == 6 and not wrong and len(good) >= 3 and all(n in told for n in facts if n not in good), told if not wrong else '', (wrong, rows))
    r, font = random.Random(5), ImageFont.truetype(r'C:\Windows\Fonts\simsun.ttc', 25)
    table = [['品名', '一季度', '二季度', '三季度', '四季度']] + [[name, *(r.randrange(1000, 90000) for _ in range(4))] for name in ('螺丝', '垫片', '轴承', '弹簧', '齿轮')]
    image = Image.new('RGB', (1150, 420), 'white')
    pen = ImageDraw.Draw(image)
    for y, row in enumerate(table):
        for x, v in enumerate(row):
            pen.text((50 + 215 * x, 40 + 58 * y), f'{v:,}' if isinstance(v, int) else v, font=font, fill='black')
    image.save(job.out / '库存照片.png')
    told = job.do('import', path='桌面\\库存照片.png')
    got = job.cells('库存照片') if 'REFUSED' not in told else []
    task(18, 'a picture of a table with 20 figures', len(got) == 6 and all(near(a, b) for x, y in zip(got[1:], table[1:]) for a, b in zip(x[1:], y[1:])) and got[0][1:] == table[0][1:], told, got)
    job.do('new', sheet='差旅单')
    job.do('write', cells={'A1': '差旅费报销单', 'A2': '姓名', 'C2': '部门', 'A4': '日期', 'B4': '费用类型', 'C4': '张数', 'D4': '金额', 'D5': None, 'A8': '合计', 'C8': '=SUM(C5:C7)', 'D8': '=SUM(D5:D7)'})
    costs = [[f'2026-06-{d:02}', r.choice(('车票', '住宿', '餐费')), r.randint(1, 4), round(r.uniform(20, 900), 2)] for d in range(1, 13)]
    job.do('write', new_sheet='流水', rows=[['日期', '费用类型', '张数', '金额'], *costs])
    told = job.do('form', sheet='差旅单', values={'姓名': '赵敏', '部门': '采购部'}, to='赵敏差旅', **{'from': '流水'})
    page = job.cells('赵敏差旅', 'A1:D20')
    last = next((x for x in page if x[0] == '合计'), [None] * 4)
    task(19, 'a form with room for three rows takes twelve', page[1][1] == '赵敏' and page[1][3] == '采购部' and last[2] == sum(x[2] for x in costs) and near(round(last[3] or 0, 2), round(sum(x[3] for x in costs), 2)), told, page)
    staff = [[f'员工{i:02}', 6000 + 137 * i, 500 + 31 * i, 200 + 7 * i] for i in range(1, 13)]
    job.do('write', new_sheet='工资', rows=[['姓名', '基本工资', '奖金', '扣款'], *staff])
    job.do('column', sheet='工资', name='实发', formula='=[基本工资]+[奖金]-[扣款]')
    job.run('word', 'new', text='# 工资条\n{{姓名}} 同事：\n本月实发 {{实发}} 元，其中奖金 {{奖金}} 元。', path='桌面\\工资条模板.docx')
    told = job.run('word', 'fill', template='桌面\\工资条模板.docx', sheet='工资', name='工资条-{{姓名}}', to='桌面\\工资条')
    texts = {p.stem[4:]: job.run('files', 'read', path=str(p)).replace(',', '') for p in (job.out / '工资条').glob('*.docx')}
    task(20, 'twelve pay slips from a list', len(texts) == 12 and all(name in texts[name] and re.search(rf'实发 {base + bonus - off}(?:\.00?)? 元', texts[name]) and re.search(rf'奖金 {bonus}(?:\.00?)? 元', texts[name]) for name, base, bonus, off in staff), told, list(texts.items())[:1])
    body, want = [], {}
    for area in ('东区', '西区', '南区'):
        first = True
        sums = [0, 0]
        for item in ('甲', '乙', '丙'):
            a, b = r.randrange(50, 500), r.randrange(50, 500)
            body.append([area if first else '', item, a, b])
            first, sums = False, [sums[0] + a, sums[1] + b]
        want[area] = sums
        body.append(['小计', '', *sums])
    body.append(['总计', '', sum(v[0] for v in want.values()), sum(v[1] for v in want.values())])
    job.do('write', new_sheet='区域月报', rows=[['2026年6月区域销售报表', '', '', ''], ['单位：千元', '', '', ''], ['区域', '产品', '6月', ''], ['', '', '计划', '实际'], *body])
    for area in ('A1:D1', 'A3:A4', 'B3:B4', 'C3:D3', 'A5:A7', 'A9:A11', 'A13:A15'):
        job.do('format', sheet='区域月报', range=area, merge=True)
    told = job.do('summary', sheet='区域月报', rows=['区域'], values=['6月-计划:sum', '6月-实际:sum'], to='区域合计')
    got = {x[0]: x[1:3] for x in lines(job, '区域合计')}
    task(21, 'sums from a report with merged cells and subtotals', all(got.get(k) == v for k, v in want.items()) and got.get('合计') == [sum(v[i] for v in want.values()) for i in (0, 1)] and '千元' in told, told, got)
    told = job.do('split', sheet='流水', by='费用类型', into='files', to='桌面\\按类型', name='{费用类型}')
    kinds = group(costs, lambda x: x[1], lambda x: x[3])
    back = job.do('combine', folder='桌面\\按类型', to='再合并')
    got = group(lines(job, '再合并'), lambda x: x[[*job.cells('再合并')[0]].index('费用类型')], lambda x: x[[*job.cells('再合并')[0]].index('金额')])
    task(22, 'one file for each kind of cost, and together again', {p.stem for p in (job.out / '按类型').glob('*.xlsx')} == set(kinds) and same(got, kinds), told + back, got)
    mess = job.out / '杂物'
    mess.mkdir()
    for n in range(4):
        (mess / f'合同{n}.txt').write_text(f'采购合同 {n}', 'utf-8')
        (mess / f'发票{n}.txt').write_text(f'发票 {n}', 'utf-8')
    (mess / '合同副本.txt').write_text('采购合同 2', 'utf-8')
    twice = job.run('files', 'duplicates', folder='桌面\\杂物')
    told = job.run('files', 'sort', folder='桌面\\杂物', rules={'合同': ['合同'], '票': ['发票']})
    task(23, 'find the double file and sort nine by name', '合同副本' in twice and '合同2' in twice and len(list((mess / '合同').glob('*'))) == 5 and len(list((mess / '票').glob('*'))) == 4, told, twice)
    for m in (5, 6):
        job.csv(f'{m}月考勤.csv', [['姓名', '部门', '工时'], *([f'员工{i}', '技术' if i % 2 else '行政', 150 + m * i % 23] for i in range(1, 31))])
    job.tool.flow.record.clear()
    job.do('open', path='桌面\\5月考勤.csv')
    job.do('summary', rows=['部门'], values=['工时:sum', '工时:avg'], to='工时汇总')
    job.do('save', path='桌面\\5月工时.xlsx')
    job.run('flow', 'save', name='工时')
    told = job.run('flow', 'run', name='工时', files=['6月考勤.csv'])
    want = {k: sum(150 + 6 * i % 23 for i in range(1, 31) if (i % 2 == 1) == (k == '技术')) for k in ('技术', '行政')}
    task(24, 'last month done again with the file of this month', same({x[0]: x[1] for x in lines(job, '工时汇总') if x[0] in want}, want) and (job.out / '6月工时.xlsx').exists(), told, lines(job, '工时汇总'))


def office(job):
    """Tasks 25-30: a report, its next month, two versions of a contract, corrections, slides and one changed chart."""
    r = random.Random(12)

    def month(name):
        rows = [[a, r.randrange(2000, 9000), r.randrange(1000, 2000)] for a in ('上海', '广州', '成都', '武汉')]
        job.do('new', sheet='汇总')
        job.do('write', sheet='汇总', at='A1', rows=[['城市', '销售额', '费用'], *rows])
        job.do('chart', sheet='汇总', kind='bar', x='城市', y=['销售额'], title='各城市销售额')
        job.do('save', path=f'桌面\\{name}.xlsx')
        return rows
    later, now = month('8月'), month('7月')
    top = max(now, key=lambda x: x[1])
    told = job.run('word', 'new', title='7月经营报告', blocks=['## 概况', f'{top[0]}销售额最高，为 {top[1]:,} 元。', {'table': {'sheet': '汇总'}}, {'chart': '各城市销售额'}], path='桌面\\经营报告.docx')

    def table(d):
        cells = [str(c.Range.Text).strip('\r\x07').replace(',', '') for c in d.Tables(1).Range.Cells]
        return [[cells[i], *(float(v) for v in cells[i + 1:i + 3])] for i in range(3, len(cells) - 2, 3)]
    task(25, 'a report with a table and a chart from Excel', job.word(table) == now and job.word(lambda d: d.InlineShapes.Count) == 1, told, job.word(table))
    told = job.run('word', 'update', book='桌面\\8月.xlsx')
    changed = f'{top[1]:,}' in told.split('Correct this now')[-1] and 'Correct this now' in told
    task(26, 'the same report with the figures of August, the old sentence named', job.word(table) == later and changed, told, job.word(table))
    base = '# 服务合同\n甲方支付服务费 86,400 元，分 12 期。\n## 期限\n自 2026 年 7 月 1 日起至 2027 年 6 月 30 日止。\n## 违约\n逾期付款按日支付 0.05% 违约金，上限为总价的 10%。\n## 其他\n争议由甲方所在地法院管辖。'
    other = base.replace('86,400', '88,400').replace('12 期', '10 期').replace('6 月 30 日', '5 月 31 日').replace('0.05%', '0.5%').replace('甲方所在地', '乙方所在地')
    job.run('word', 'new', text=base, path='桌面\\合同一稿.docx')
    job.run('word', 'new', text=other, path='桌面\\合同二稿.docx')
    told = job.run('word', 'compare', path='桌面\\合同一稿.docx', **{'with': '桌面\\合同二稿.docx'})
    task(27, 'five changes in a contract, four of them figures', all(w in told for w in ('86,400', '88,400', '0.05', '0.5', '乙方')) and re.search(r'"12\D*" → "10', told) and re.search(r'30', told) and re.search(r'31', told), told)
    job.run('word', 'open', path='桌面\\合同一稿.docx')
    told = job.run('word', 'replace', pairs={'86,400': '80,000', '0.05%': '0.03%'}, track=True)
    job.run('word', 'comment', comments=[{'on': '上限为总价的 10%', 'text': '建议 5%'}])
    seen = job.word(lambda d: (d.Revisions.Count, d.Comments.Count, str(d.Comments(1).Scope.Text)))
    job.word(lambda d: d.Revisions.RejectAll())
    task(28, 'corrections that the other side sees and can turn down', seen == (4, 1, '上限为总价的 10%') and '86,400' in job.word(lambda d: str(d.Content.Text)) and '80,000' not in job.word(lambda d: str(d.Content.Text)), told, seen)
    told = job.run('slides', 'new', title='7月经营汇报', path='桌面\\汇报.pptx', slides=[{'title': '各城市销售', 'chart': {'kind': 'column', 'sheet': '汇总', 'x': '城市', 'y': ['销售额', '费用'], 'title': '销售额和费用'}}, {'title': '明细', 'table': {'sheet': '汇总'}}])

    def shapes(d, at, kind):
        return next(s for s in (d.Slides(at).Shapes(n) for n in range(1, d.Slides(at).Shapes.Count + 1)) if getattr(s, kind))
    chart = lambda d: job.tool.slides._shown_chart(shapes(d, 2, 'HasChart').Chart)
    cells = lambda d: [[str(shapes(d, 3, 'HasTable').Table.Cell(y, x).Shape.TextFrame.TextRange.Text).replace(',', '') for x in (1, 2, 3)] for y in range(2, 6)]
    want = ([x[0] for x in now], {'销售额': [x[1] for x in now], '费用': [x[2] for x in now]})
    shown = job.slides(chart)
    task(29, 'slides with a chart and a table from Excel', shown == want and [[a, float(b), float(c)] for a, b, c in job.slides(cells)] == now, told, (shown, job.slides(cells)))
    told = job.run('slides', 'update', book='桌面\\8月.xlsx')
    want = ([x[0] for x in later], {'销售额': [x[1] for x in later], '费用': [x[2] for x in later]})
    fresh = job.slides(chart)
    more = job.run('slides', 'chart', slide=2, values={'费用': {'成都': 1234}})
    want[1]['费用'][2], before = 1234, want[1]['费用'][2]
    task(30, 'the slides with the figures of August, then one figure by hand', fresh[1]['费用'][2] == before and fresh[1]['销售额'] == want[1]['销售额'] and job.slides(chart) == want and [[a, float(b), float(c)] for a, b, c in job.slides(cells)] == later, told + more, (fresh, job.slides(chart)))


if __name__ == '__main__':
    live_reshape.main({f.__name__: f for f in (trade, money, paper, office)}, __file__)
