"""Invoices, pictures of tables and flows with the real Excel, Word and recognition of Windows. The invoices are made up.

Run: python -B test/live_flows.py            all scenarios side by side
     python -B test/live_flows.py bills      one of them
"""
from datetime import datetime
import time

import live_reshape
from live_reshape import check, near


def bills(job):
    """A folder with pictures, a scan of two pages, a turned page, a double one, a wrong one and something else."""
    from PIL import Image
    import sample_invoices as made
    import tables
    folder = job.out / '发票'
    folder.mkdir()
    facts = {}
    for n in range(5):
        facts[f'票{n}.png'] = made.invoice(n, seed='live')
        made.draw(facts[f'票{n}.png'], scale=.8 if n % 2 else 1).save(folder / f'票{n}.png')
    facts['横拍.jpg'] = made.invoice(7, seed='live')
    made.draw(facts['横拍.jpg']).rotate(90, expand=True).save(folder / '横拍.jpg', quality=92)
    facts['算错.png'] = made.invoice(8, seed='live', wrong=9000)
    made.draw(facts['算错.png']).save(folder / '算错.png')
    two = [made.invoice(10, seed='live'), made.invoice(11, seed='live')]
    made.save_pdf([made.draw(f) for f in two], folder / '扫描.pdf')
    made.draw(facts['票0.png']).save(folder / '重复的票.png')
    made.draw(made.invoice(12, seed='live'), blur=2.6, noise=60, scale=.6).save(folder / '看不清.png')
    Image.new('RGB', (900, 600), 'lightblue').save(folder / '风景.jpg')
    began = time.monotonic()
    told = job.do('invoices', folder='桌面\\发票', buyer='杭州东方商贸有限公司')
    took = time.monotonic() - began
    rows = {r[0]: r for r in job.cells('发票清单')[1:]} if 'REFUSED' not in told else {}
    check(f'every file has its row, {took:.0f} s', len(rows) == 12, (told, list(rows)))
    facts.update({'扫描.pdf': two[0], '扫描.pdf 第 2 页': two[1]})
    silent, right = [], 0
    for name, row in rows.items():
        if row[9] != '已核对':
            continue
        f = facts[name]
        day = tables.serial(datetime.strptime(f['date'], '%Y年%m月%d日'))
        good = row[1] == f['number'] and row[2] == day and row[3] == f['seller'] and row[4] == f['buyer'] and all(near(a, b / 100) for a, b in zip(row[5:8], (f['net'], f['tax'], f['total'])))
        right += good
        silent += [] if good else [(row, f)]
    check('not one checked row has a wrong value', not silent and right >= 6, (right, silent, told))
    check('the turned page is read', rows['横拍.jpg'][1] == facts['横拍.jpg']['number'], rows['横拍.jpg'])
    check('the wrong total is found', rows['算错.png'][9] == '请核对' and '大写' in rows['算错.png'][10], rows['算错.png'])
    check('the double one is found', {rows['票0.png'][9], rows['重复的票.png'][9]} >= {'重复'}, (rows['票0.png'], rows['重复的票.png']))
    check('blurred and landscape are not checked', rows['看不清.png'][9] != '已核对' and rows['风景.jpg'][9] == '没认出', (rows['看不清.png'], rows['风景.jpg']))
    good = sum(facts[n]['total'] for n, r in rows.items() if r[9] == '已核对')
    check('the sum in the answer is that of the checked ones', f'{good / 100:,.2f}' in told and 'Tell the user' in told, told)
    told = job.do('invoices', files=['发票\\票1.png'], buyer='别的公司', to='抬头')
    check('another buyer is told', job.cells('抬头')[1][9] == '请核对' and '抬头' in job.cells('抬头')[1][10], told)
    text = job.run('files', 'read', path='桌面\\发票\\票1.png')
    check('the words of a picture', facts['票1.png']['number'] in text and facts['票1.png']['seller'] in text, text)
    text = job.run('files', 'read', path='桌面\\发票\\扫描.pdf')
    check('the words of a scan, both pages', two[0]['number'] in text and two[1]['number'] in text, text)


def picture(job):
    """A table on a picture as a sheet, and a text PDF whose figures are compared with its own text."""
    from PIL import Image, ImageDraw, ImageFont
    font = ImageFont.truetype(r'C:\Windows\Fonts\msyh.ttc', 26)
    rows = [['门店', '一月', '二月', '三月'], ['人民路店', '12,350.50', '13,020.00', '15,871.25'], ['解放路店', '8,900.00', '9,120.75', '9,888.00'],
            ['中山路店', '20,115.30', '19,804.60', '21,450.90'], ['合计', '41,365.80', '41,945.35', '47,210.15']]

    def draw(table, path):
        image = Image.new('RGB', (1200, 420), 'white')
        pen = ImageDraw.Draw(image)
        for r, row in enumerate(table):
            for c, text in enumerate(row):
                pen.text((60 + 280 * c, 40 + 66 * r), text, font=font, fill='black')
            pen.line((40, 92 + 66 * r, 1160, 92 + 66 * r), fill='gray')
        image.save(path)
    draw(rows, job.out / '门店.png')
    image = Image.new('RGB', (1300, 300), 'white')
    for n, line in enumerate(('請求書の内容をご確認ください。', '合計金額は 128,400 円です。支払期限までにお振り込みをお願いします。', '担当の者がご連絡いたします。')):
        ImageDraw.Draw(image).text((40, 40 + 70 * n), line, font=ImageFont.truetype(r'C:\Windows\Fonts\meiryo.ttc', 28), fill='black')
    image.save(job.out / '日本語.png')
    text = job.run('files', 'read', path='桌面\\日本語.png')
    check('a Japanese page', 'ください' in text and '128,400' in text and 'お願いします' in text, text)
    told = job.do('import', path='桌面\\门店.png')
    want = [[row[0], *(float(v.replace(',', '')) if r else v for v in row[1:])] for r, row in enumerate(rows)]
    got = job.cells('门店') if 'REFUSED' not in told else []
    check('names and figures of the picture', len(got) == 5 and all(near(a, b) for x, y in zip(got, want) for a, b in zip(x, y)), (got, told))
    check('they can be calculated with', job.do('calc', formula='=SUM(门店!B2:B4)').find('41,365.8') >= 0 or '41365.8' in job.do('calc', formula='=SUM(门店!B2:B4)'), job.do('calc', formula='=SUM(门店!B2:B4)'))
    wrong = [list(r) for r in rows]
    wrong[4][2] = '41,954.35'
    draw(wrong, job.out / '错表.png')
    told = job.do('import', path='桌面\\错表.png')
    check('a total that does not fit is told', 'adds up to 41,945.35' in told, told)
    job.run('word', 'new', text='# 电子发票（普通发票）\n发票号码：26441000000012345678\n开票日期：2026年03月05日\n购买方名称：杭州东方商贸有限公司\n销售方名称：上海瑞丰物流有限公司\n\n| 项目名称 | 金额 | 税率 | 税额 |\n|---|---|---|---|\n| 运输 | 1000.00 | 9% | 90.00 |\n| 合计 | ¥1000.00 | | ¥90.00 |\n\n价税合计（大写）：壹仟零玖拾元整（小写）¥1090.00')
    job.run('word', 'export', path='桌面\\电子票.pdf')
    told = job.do('invoices', files=['电子票.pdf'], to='电子票')
    row = job.cells('电子票')[1]
    check('an electronic invoice', row[1] == '26441000000012345678' and near(row[7], 1090) and near(row[5], 1000) and near(row[6], 90), (row, told))


def month(job):
    """A whole month's work is saved as a flow and done again with next month's file, without a model."""
    import random
    dice = random.Random(5)
    data = {m: [['日期', '地区', '产品', '销售额', '成本'], *([f'2026-{m:02}-{dice.randint(1, 28):02}', dice.choice('东南西北') + '区', dice.choice(('甲', '乙', '丙')), dice.randint(100, 9000), dice.randint(50, 80)] for _ in range(120))] for m in (3, 4)}
    for m, rows in data.items():
        job.do('new', sheet='明细')
        job.do('write', sheet='明细', at='A1', rows=rows)
        job.do('save', path=f'桌面\\{m}月.xlsx')
    job.tool.flow.record.clear()
    job.tool.words = lambda: '做3月的月报'
    job.do('open', path='桌面\\3月.xlsx')
    job.do('look')
    job.do('summary', sheet='明细', rows='地区', values=['销售额:sum', '成本:sum'], to='汇总', sort='销售额 desc')
    job.do('chart', sheet='汇总', kind='column', x='地区', y=['销售额'], title='3月各区销售')
    job.do('save', path='桌面\\3月汇总.xlsx')
    told = job.run('word', 'new', blocks=['# 3月销售月报', '各区情况见下表。', '本月最高的是北区，达到 99,999 元。', {'table': {'sheet': '汇总'}}, {'chart': '3月各区销售'}], path='桌面\\3月月报.docx')
    check('the work itself', 'REFUSED' not in told, told)
    told = job.run('flow', 'save', name='月报')
    check('saved, and the typed figure is named', '已保存流程「月报」' in told and '99,999' in told and '桌面' not in told, told)
    began = time.monotonic()
    told = job.run('flow', 'run', name='月报', files=['4月.xlsx'])
    check(f'done again in {time.monotonic() - began:.0f} s', '做完了' in told and '3月换成了4月' in told, told)
    want = {}
    for _, area, _, sales, cost in data[4][1:]:
        a, b = want.get(area, (0, 0))
        want[area] = a + sales, b + cost
    got = {r[0]: r[1:3] for r in job.cells('汇总')[1:] if r[0] in want}
    check('the figures are those of April', len(got) == len(want) and all(near(got[k][0], v[0]) and near(got[k][1], v[1]) for k, v in want.items()), (got, want))
    check('new files, the old ones stay', all((job.out / n).exists() for n in ('3月汇总.xlsx', '4月汇总.xlsx', '3月月报.docx', '4月月报.docx')), [p.name for p in job.out.iterdir()])
    text, cells = job.word(lambda d: (str(d.Content.Text), [str(c.Range.Text).strip('\r\x07') for c in d.Tables(1).Range.Cells]))
    top = max(want, key=lambda k: want[k][0])
    check('the report has April in its title and its table', '4月销售月报' in text and any(f'{want[top][0]:,}' in c for c in cells), (text, cells))
    check('the sentence with the old figure is named', '99,999' in told and '请核对' in told, told)
    told = job.run('flow', 'run', name='月报')
    check('once more with the first file, nothing is overwritten', '做完了' in told and len(list(job.out.glob('3月月报*.docx'))) == 2, (told, [p.name for p in job.out.iterdir()]))
    check('REFUSED for a flow that is not there', 'REFUSED' in job.run('flow', 'run', name='周报'))
    check('listed and deleted', '月报' in job.run('flow', 'list') and '已删除' in _said(job, '删除流程月报', 'delete'))


def typed(job):
    """The steps a real model took: it typed the table and the sentences, and gave "text" and "blocks" together."""
    import random
    dice, sums = random.Random(7), {}
    for m in (3, 4):
        rows = [[f'2026-{m:02}-{dice.randint(1, 28):02}', '东南西北'[i % 4] + '区', dice.randint(100, 9000)] for i in range(116 + m)]
        job.do('new', sheet='明细')
        job.do('write', sheet='明细', at='A1', rows=[['日期', '地区', '销售额'], *rows])
        job.do('save', path=f'桌面\\{m}月明细.xlsx')
        sums[m] = {a: sum(r[2] for r in rows if r[1] == a) for a in ('东区', '南区', '西区', '北区')}
    job.tool.flow.record.clear()
    job.tool.words = lambda: '做3月的报告和PPT'
    job.do('open', path='桌面\\3月明细.xlsx')
    job.do('summary', sheet='明细', rows='地区', values=['销售额:sum'], to='地区汇总')
    job.do('chart', sheet='地区汇总', kind='column', x='地区', y=['销售额合计'], title='3月各地区')
    order, total = [r[0] for r in job.cells('地区汇总')[1:5]], sum(sums[3].values())
    lines = [[a, f'{sums[3][a]:,}'] for a in order] + [['合计', f'{total:,}']]
    text = f'# 3月报告\n\n本月共 119 笔，销售额合计 {total:,} 元。\n\n| 地区 | 销售额（元） |\n| --- | ---: |\n' + '\n'.join(f'| {a} | {b} |' for a, b in lines)
    told = job.run('word', 'new', title='3月报告', text=text, blocks=['text', {'chart': '3月各地区'}, 'text', f'## 分析\n\n- 最高的是{order[0]}（{sums[3][order[0]]:,} 元）。'], path='桌面\\3月报告.docx')
    check('typed: the table is linked, nothing is left out', 'linked to it' in told and '1 charts' in told and '1 tables' in told and 'Correct this' not in told, told)
    told = job.run('slides', 'new', slides=[{'title': '3月各地区', 'table': [['地区', '销售额（元）'], *lines]}, {'title': '结论', 'bullets': [f'合计 {total:,} 元', f'{order[0]}最高']}], path='桌面\\3月报告.pptx')
    check('typed: a table on a slide too', 'linked to it' in told, told)
    told = job.run('flow', 'save', name='报告')
    check('typed: saved', '已保存流程' in told, told)
    told = job.run('flow', 'run', name='报告', files=['4月明细.xlsx'])
    text, cells, n = job.word(lambda d: (str(d.Content.Text), [str(c.Range.Text).strip('\r\x07') for c in d.Tables(1).Range.Cells], d.InlineShapes.Count))
    fresh = {f'{v:,}' for v in sums[4].values()} | {f'{sum(sums[4].values()):,}'}
    check('typed: the table has the figures of April and its own header', fresh <= set(cells) and cells[1] == '销售额（元）' and n == 1, (cells, fresh, told))
    check('typed: the title stands once', text.count('4月报告') == 1, text)
    check('typed: the sentence too', f'本月共 120 笔，销售额合计 {sum(sums[4].values()):,} 元。' in text, text)
    check('typed: a judgement is marked in the file and told', f'【待更新】最高的是{order[0]}' in text and '【待更新】' in told and text.count('【待更新】') == 1 and '检查发现' not in told, (text, told))
    said = job.run('slides', 'read', slide=1) + job.run('slides', 'read', slide=2)
    check('typed: slides', all(v in said for v in fresh) and f'【待更新】{order[0]}最高' in said and f'合计 {total:,}' not in said, said)


def _said(job, words, op):
    job.tool.words = lambda: words
    return job.run('flow', op, name='月报')


if __name__ == '__main__':
    live_reshape.main({f.__name__: f for f in (bills, picture, month, typed)}, __file__)
