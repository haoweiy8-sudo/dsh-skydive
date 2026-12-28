"""Whole office jobs in the real Excel, Word and PowerPoint, with a scripted model. Every number is compared with a separate calculation.

Each scenario runs in its own process with programs of its own and ends only those. No model is called, no mouse is used.
Run: python -B test/live_office.py            all scenarios side by side
     python -B test/live_office.py analyse    one of them
"""
import csv
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent / 'live-office-out'
sys.path[:0] = [str(HERE.parent), str(HERE)]
rows = []


def line(verb, **args):
    return json.dumps({'verb': verb, **args}, ensure_ascii=False) + '\n'


def check(what, good, more=''):
    rows.append(bool(good))
    print('PASS' if good else 'FAIL', what, '' if good else str(more)[:900], flush=True)


class Job:
    def __init__(self, name):
        import live_lab as lab
        import com
        import work
        self.lab, self.com = lab, com
        com.PIDS = set()  # from now on only programs that this test has started are seen
        create = com.create

        def alone(program):  # two tests that start the same program at once could take each other's
            lock = ROOT / 'starting'
            while True:
                try:
                    os.close(os.open(lock, os.O_CREAT | os.O_EXCL))
                    break
                except FileExistsError:
                    time.sleep(.2)
            try:
                return create(program)
            finally:
                lock.unlink()
        com.create = alone
        self.out = ROOT / name
        shutil.rmtree(self.out, ignore_errors=True)
        self.out.mkdir(parents=True)
        self.script = lab.Script()
        self.session = lab.Session(lab.Settings(memory=False, yieldToUser=False), self.script)
        self.tool = work.Work(lab.SCREEN, home=self.out / 'home')
        self.tool.files.places = {k: self.out for k in ('desktop', 'documents', 'downloads')}
        import voice
        real = voice.make_engine

        def made(*a, **k):
            engine = real(*a, **k)
            engine.executor.work = self.tool
            return engine
        voice.make_engine = made

    def ask(self, text, *replies, limit=100, **options):
        """(what the model was told, seconds)"""
        self.script.replies, self.script.asked = [*replies, 'done "好"\n'], []
        took = self.session.ask(text, limit=limit, **options)
        return self.script.asked, took

    def cells(self, sheet, area):
        def work():
            book = self.tool.excel.attach(None)
            try:
                got = book.Worksheets(sheet).Range(area).Value2
                return [list(r) for r in got] if isinstance(got, tuple) else got
            finally:
                self.tool.excel.app = None
        return self.com.WORKER.run(work, 30)

    def end(self):
        self.session.close()

        def bye():
            for app, book in self.tool.excel._books():
                app.DisplayAlerts = False
                book.Close(False)
        try:
            self.com.WORKER.run(bye, 10)
        except Exception:
            pass
        for pid in self.com.PIDS:
            subprocess.run(['taskkill', '/F', '/PID', str(pid)], capture_output=True)


def analyse(job):
    """An untidy file of 3,000 orders: clean, analyse, filter, chart, diagram, pivot, check, save."""
    import office_data as d
    dirty, truth = d.sales(3000)
    with open(job.out / '订单.csv', 'w', encoding='gb18030', newline='') as f:
        csv.writer(f).writerows([d.HEADER] + dirty)
    asked, took = job.ask('打开桌面的订单.csv，清洗后做一份完整的数据分析，保存成订单分析',
                          line('excel', op='open', path='桌面\\订单.csv'),
                          line('excel', steps=[dict(op='clean', to='干净数据'),
                                               dict(op='analyze', sheet='干净数据', values=['销售额'], by=['地区', '产品'],
                                                    title='订单分析')]),
                          line('excel', steps=[dict(op='summary', sheet='干净数据', rows=['地区'],
                                                    values=['销售额:sum', '数量:sum'], share=True, to='地区汇总'),
                                               dict(op='chart', sheet='干净数据', kind='heatmap', x='日期:month', y=['销售额'],
                                                    by='地区', title='月份和地区'),
                                               dict(op='filter', sheet='干净数据', where=['地区=华东', '销售额>=30000'],
                                                    sort=['销售额 desc'], to='华东大单'),
                                               {'op': 'relation', 'sheet': '干净数据', 'from': '地区', 'target': '产品',
                                                'weight': '销售额', 'title': '地区和产品'},
                                               dict(op='pivot', sheet='干净数据', rows=['产品'], cols=['日期:quarter'],
                                                    values=['销售额'], slicers=['地区'])]),
                          line('excel', op='check'), line('excel', op='save', path='桌面\\订单分析.xlsx'))
    check(f'分析 3000 行杂乱订单，全程 {took:.0f} 秒，{len(asked)} 轮', len(asked) == 6 and 'ERR(' not in ' '.join(asked),
          job.lab.told(job.script))
    total = {r[0]: r[1] for r in job.cells('地区汇总', 'A2:B5')}
    right = d.by(truth, 2)
    check('分地区合计分毫不差', total.keys() == right.keys() and all(abs(total[k] - right[k]) < .01 for k in right),
          (total, right))
    big = [r for r in truth if r[2] == '华东' and r[7] >= 30000]
    got = job.cells('华东大单', f'A2:H{len(big) + 2}')
    check('筛选的行数和排序都对', [r[7] for r in got[:-1]] == sorted((r[7] for r in big), reverse=True) and got[-1][0] is None,
          len(big))
    check('没有公式错误，没有空图表', 'No formula errors and no empty charts' in asked[-2], asked[-2][:600])
    check('文件已存好，原文件没有动', (job.out / '订单分析.xlsx').stat().st_size > 50_000
          and (job.out / '订单.csv').read_bytes()[:4] == '订单'.encode('gb18030'))
    check('没有动过鼠标', not job.session.actions, job.session.actions)
    asked, _ = job.ask('把最后那一步撤销', line('excel', op='undo'))
    check('下一句话还能撤销上一步', 'Undone' in asked[-1], asked[-1][:400])


def month(job):
    """Six monthly files into one table, then a Word report and slides with the same figures."""
    import office_data as d
    folder, sums = job.out / '月报', {}
    folder.mkdir()
    for m in range(1, 7):
        _, truth = d.sales(80, seed=m, dirty=False)
        sums[m] = sum(r[7] for r in truth)
        with open(folder / f'{m}月.csv', 'w', encoding='utf-8-sig', newline='') as f:
            csv.writer(f).writerows([d.HEADER] + truth)
    asked, took = job.ask('把月报文件夹里的表合并，按月汇总，写成 Word 报告和 PPT',
                          line('excel', steps=[dict(op='combine', folder='桌面\\月报', to='全部'),
                                               dict(op='summary', rows=['来源'], values=['销售额:sum'], to='按月',
                                                    growth=True),
                                               dict(op='chart', sheet='按月', kind='column', x='来源', y=['销售额合计'],
                                                    title='每月销售额')]),
                          line('word', op='new', title='上半年销售报告', toc=True, path='桌面\\报告.docx',
                               blocks=['## 一、总体情况\n上半年的**“数据”**如下。', {'table': {'sheet': '按月'}}, {'chart': '每月销售额'},
                                       '## 二、下一步\n1. 继续跟进']),
                          line('slides', op='new', title='上半年销售', path='桌面\\汇报.pptx', slides=[
                              {'title': '每月销售额', 'chart': '每月销售额', 'bullets': ['一共六个月']},
                              {'title': '走势', 'chart': {'kind': 'line', 'x': [f'{m}月' for m in sums],
                                                        'y': {'销售额': [round(v) for v in sums.values()]}}},
                              {'title': '分工', 'relation': {'edges': [['经理', '华东'], ['经理', '华南']]}}]),
                          line('word', op='export', path='桌面\\报告.pdf'), line('slides', op='export', path='桌面\\汇报.pdf'))
    check(f'六个文件合成一张表、一份报告、一份 PPT，{took:.0f} 秒', len(asked) == 6 and 'ERR(' not in ' '.join(asked),
          job.lab.told(job.script))
    got = {str(r[0]): r[1] for r in job.cells('按月', 'A2:B7')}
    check('每个月的合计都对', all(abs(got.get(f'{m}月', 0) - v) < .01 for m, v in sums.items()), (got, sums))
    text = job.tool.files.do({'op': 'read', 'path': '报告.pdf'})
    check('报告里的数字和表格一致', all(f'{v:,.2f}' in text for v in sums.values()) and '“数据”' in text, text)
    slides = job.tool.files.do({'op': 'read', 'path': '汇报.pptx'})
    check('PPT 三页都在', all(w in slides for w in ('每月销售额', '走势', '经理')), slides)


def guarded(job):
    """A file of the user: nothing is lost, risky things are asked, strange content does nothing."""
    path = job.out / '台账.csv'
    path.write_text('编号,名称,金额\n001,甲,10\n002,乙,20\n003,"=HYPERLINK(""http://x"")",30\n', 'utf-8')
    asked, _ = job.ask('打开桌面的台账', line('excel', op='open', path='桌面\\台账.csv'),
                       line('excel', op='save', path='桌面\\台账本.xlsx'))
    check('编号的零还在，带等号的文字没有变成公式', job.cells('台账', 'A2') == '001' and job.cells('台账', 'B4').startswith('=HYPERLINK'),
          asked[-1][:400])
    job.tool.excel.made.clear()  # as if the user had made this workbook
    asked, _ = job.ask('把乙的金额改一下', line('excel', op='write', at='C3', rows=[[99]]))
    check('已有内容不会被直接盖掉', job.cells('台账', 'C3') == 20 and 'Not written' in asked[-1], asked[-1][:400])
    asked, _ = job.ask('看看这个表', line('excel', op='delete', where=['金额>=10']))
    check('没说要删就先问，不同意就不删', job.session.prompts and job.session.prompts[0][0] == 'delete'
          and job.cells('台账', 'C2') == 10, job.session.prompts)
    asked, _ = job.ask('把金额大于 15 的行删掉', line('excel', op='delete', where=['金额>15']), line('excel', op='undo'))
    check('你说了删就直接删，撤销后数字还是数字', not job.session.prompts and job.cells('台账', 'C3') == 20,
          (job.session.prompts, asked[-1][:300]))
    check('改动前留了备份', any((job.out / 'home' / 'backups').glob('台账本-*.xlsx')))
    asked, _ = job.ask('处理表格', line('excel', op='write', new_sheet='x', rows=[['=WEBSERVICE("http://x")']]),
                       line('files', op='read', path='C:\\Windows\\win.ini'),
                       line('files', op='open', path='桌面\\a.exe'))
    check('联网公式、系统文件、程序都被拒绝', ' '.join(asked).count('ERR(') >= 3 and 'not allowed' in ' '.join(asked),
          job.lab.told(job.script))


def large(job):
    """60,000 rows, two tables that belong together, and a comparison."""
    import office_data as d
    _, truth = d.sales(60_000, dirty=False)
    for name, table in (('订单', [d.HEADER] + truth), ('客户', d.CUSTOMERS)):
        with open(job.out / f'{name}.csv', 'w', encoding='utf-8-sig', newline='') as f:
            csv.writer(f).writerows(table)
    asked, took = job.ask('合并客户等级后汇总', line('excel',
                                            steps=[dict(op='open', path='桌面\\客户.csv'),
                                                   dict(op='import', path='桌面\\订单.csv')]),
                          line('excel', steps=[{'op': 'join', 'sheet': '订单', 'with': '客户', 'on': '客户编号', 'take': ['等级'],
                                                'to': '带等级'},
                                               dict(op='summary', sheet='带等级', rows=['等级'], values=['销售额:sum'],
                                                    where=['等级 不为空'], to='各等级')]), limit=120)
    level = {r[0]: r[2] for r in d.CUSTOMERS[1:]}
    right = {}
    for r in truth:
        if level.get(r[4]):
            right[level[r[4]]] = right.get(level[r[4]], 0) + r[7]
    check(f'6 万行打开、合并、汇总，{took:.0f} 秒', 'ERR(' not in ' '.join(asked) and took < 90, job.lab.told(job.script))
    got = {r[0]: r[1] for r in job.cells('各等级', 'A2:B4')}
    check('6 万行的合计分毫不差', got.keys() == right.keys() and all(abs(got[k] - right[k]) < .1 for k in right), (got, right))


def folders(job):
    """300 mixed files, a mail merge from a list, and a table out of a web page."""
    for n in range(300):
        (job.out / f'文件{n:03}.{("jpg", "docx", "xlsx", "pdf", "mp3")[n % 5]}').write_bytes(str(n // 2
                if n % 5 == 0 and n < 20 else n).encode())
    asked, took = job.ask('把桌面的文件按类型归类，照片改成统一的名字', line('files', op='sort', folder='桌面', by='type'),
                          line('files', op='rename', folder='桌面\\图片', type='jpg', to='照片{n:03}'))
    names = sorted(p.name for p in (job.out / '图片').iterdir())
    check(f'300 个文件归类改名，{took:.0f} 秒', names == [f'照片{n:03}.jpg' for n in range(1, 61)]
          and len([p for p in job.out.rglob('*.*') if p.is_file()]) == 300, (names[:5], asked[-1][:500]))
    asked, took = job.ask('按名单生成通知书', line('word', op='new', style='公文', title='录用通知',
                                           text='{{姓名}}：\n请于 {{日期}} 到{{部门}}报到。', path='桌面\\模板.docx'),
                          line('word', op='fill', template='桌面\\模板.docx', to='桌面\\通知书', name='通知-{{姓名}}',
                               rows=[{'姓名': n, '日期': '1 月 5 日', '部门': p}
                                     for n, p in (('张三', '市场部'), ('李四', '财务部'), ('王五', '技术部'))]))
    end = time.time() + 6
    while any(job.out.glob('通知书/~$*')) and time.time() < end:
        time.sleep(.2)
    made = sorted(p.name for p in (job.out / '通知书').glob('*.docx')) if (job.out / '通知书').is_dir() else []
    text = job.tool.files.do({'op': 'read', 'path': str(job.out / '通知书' / '通知-李四.docx')}) if made else ''
    end = time.time() + 20
    while (left := list(Path(tempfile.gettempdir()).glob('skydive-word-*'))) and time.time() < end:
        time.sleep(.3)
    asked, _ = job.ask('看看文档', line('word', op='look'))
    check('开着的模板没有被改、没有被关', '{{姓名}}' in asked[-1], asked[-1][:400])
    check('临时副本已清掉', not left, left)
    check(f'按名单生成三份通知书，{took:.0f} 秒', len(made) == 3 and '李四' in text and '财务部' in text and '{{' not in text,
          (made, text[:200], asked[-1][:500]))


def again(job):
    """What went wrong with the real model: reading twice, exact shares, errors by name, writing own files again, wrong sentences, the last page."""
    import office_data as d
    _, truth = d.sales(300, dirty=False)
    with open(job.out / '销售.csv', 'w', encoding='utf-8-sig', newline='') as f:
        csv.writer(f).writerows([d.HEADER] + truth)
    ratios = {'单均': '=[销售额]/[*]', '每件占比': '=[销售额]/[数量]/1000'}
    asked, took = job.ask('分析桌面的销售.csv', line('excel', op='open', path='桌面\\销售.csv'),
                          line('excel', op='open', path='桌面\\销售.csv'),
                          line('excel', op='summary', rows=['产品'], values=['销售额:sum', '数量:sum', '*'], ratios=ratios,
                               share=True, to='产品汇总'), line('excel',
                                                            steps=[dict(op='calc', formula='=NOSUCH(1)'),
            dict(op='calc', formula='=SUM([销售额])-SUM([成本])')]),
                          line('excel', op='summary', rows=['地区', '产品', '日期:month'], values=['销售额'], to='细表',
                               sheet='销售'), line('files', op='read', path='桌面\\销售.csv', start=1))
    check(f'同一个文件只读一次，{took:.0f} 秒', 'already in the sheet "销售"' in asked[2] and 'ERR(' not in ' '.join(asked),
          job.lab.told(job.script))
    money, pieces, count = d.by(truth, 3), {}, {}
    for r in truth:
        pieces[r[3]], count[r[3]] = pieces.get(r[3], 0) + r[5], count.get(r[3], 0) + 1
    lines, heads = job.cells('产品汇总', f'A2:I{len(money) + 2}'), job.cells('产品汇总', 'A1:I1')[0]
    got = [[r[0], *(r[heads.index(n)] for n in ratios)] for r in lines]
    check('单均和占比由表格算出，和另算的一致', all(abs(r[1] - money[r[0]] / count[r[0]]) < 1e-6
                                   and abs(r[2] - money[r[0]] / pieces[r[0]] / 1000) < 1e-9 for r in got[:-1])
          and abs(got[-1][1] - sum(money.values()) / len(truth)) < 1e-6, got)
    top = max(money, key=lambda k: money[k] / count[k])
    check('结果里直接说明谁最高谁最低', f'单均: highest {top}' in asked[3], asked[3][:900])
    check('错误用名字说', '#NAME?' in asked[4] and 'VARIANT' not in asked[4], asked[4][:300])
    check('算式里可以直接写列名', f'{sum(r[7] for r in truth) - sum(r[8] for r in truth):,.2f}'[:-1] in asked[4], asked[4][:400])
    check('占比随汇总一起给出', f'手机 {money["手机"] / sum(money.values()):.2%}' in asked[3], asked[3][:900])
    check('长汇总给出 40 行，并说明怎么看其余的', asked[5].count(' | 20') >= 40 and '"op":"read","sheet":"细表"' in asked[5],
          asked[5][:300])
    check('从头读不会少一个字', '订单编号,' in asked[6], asked[6][:300])
    asked, _ = job.ask('写一份报告', line('excel', op='chart', sheet='销售', kind='column', x='地区', y=['销售额:sum'],
                                     title='各地区销售额'),
                       line('word', op='new', title='报告', path='桌面\\报告.docx',
                            blocks=[{'text': '# 一、地区\n正文\n\n| 地区 | 数 |\n|---|---|\n| 甲 | 1 |\n',
                                     'blocks': [{'chart': '各地区销售额'}]}, {'text': '# 二、建议\n1. 跟进'}]))
    with zipfile.ZipFile(job.out / '报告.docx') as pack:
        check('写在段落里一层的图表也进了 Word', any(n.startswith('word/media/') for n in pack.namelist())
              and 'no charts' not in asked[-1], (pack.namelist(), asked[-1][:500]))
    asked, _ = job.ask('把三张发票做成表，算合计', line('excel', steps=[
        {'op': 'write', 'new_sheet': '发票',
         'rows': [['发票号', '金额'], ['24317781', 10], ['24312088', 20], ['24310416', 40], ['合计', '=SUM(B2:B4)']],
         'header': ['发票号', '金额']},
        {'op': 'format', 'range': 'A1:B1', 'bold': True, 'fill': '#D9EAD3'},
        {'op': 'write', 'new_sheet': '漏', 'rows': [['号', '金额'], ['a', 10], ['b', 20], ['合计', '=SUM(B2:B2)']]}]))
    told, _ = job.ask('只留前两行', line('excel',
                                    steps=[{'op': 'delete', 'sheet': '漏', 'rows': [3]},
                                           {'op': 'filter', 'sheet': '漏', 'where': ['金额>5'], 'top': 1},
                                           {'op': 'format', 'sheet': '漏', 'columns': ['B'], 'number': '0.00'}]))
    head, _ = job.ask('把书放进一个新的 Excel，按价格排序',
                      line('excel', op='import', text='标题\t网址\t内容\nA\thttps://a.b/1\t5\nB\thttps://a.b/2\t7\n',
                           name='书'),
                      line('excel', op='write', at='A1', rows=[['书名', '价格', '链接']], overwrite=True),
                      line('excel', op='sort', by=['价格 desc']),
                      line('excel', steps=[{'op': 'write', 'at': 'A1', 'rows': [['书名', '链接', '价格']], 'overwrite': True},
                                           {'op': 'sort', 'by': ['价格 desc']}]))
    check('要新的 Excel 就给新的，不放进上一个文件', 'Sheets: "书" A1:C3\n' in head[1], head[1][:900])
    check('表头写反了马上指出，也不会照着排序', 'wrong order' in head[2] and 'Not sorted' in head[3]
          and 'First: B | https://a.b/2 | 7' in head[4], head[2:])
    check('按行号删除，少量筛选结果直接显示，列可以用字母', 'Deleted 1 rows from "漏": b | 20' in told[-1] and 'a | 10' in told[-1]
          and 'number format of B2' in told[-1], told[-1][:900])
    check('表头不会写两遍，合计直接报出来，漏加一行会指出', 'B5 = 70' in asked[-1] and 'leaves out B3 (20)' in asked[-1]
          and '"发票"' in asked[-1].split('2: Changed')[1][:40], asked[-1][:900])
    low, table = min(money, key=money.get), [['产品', '销售额(元)'], *[[k, round(v, 2)] for k, v in money.items()]]
    wrong = next(k for k in money if k != low and k != max(money, key=money.get))
    asked, took = job.ask('做一份PPT', line('slides', op='new', title='汇报', path='桌面\\汇报.pptx',
                                         slides=[{'title': f'{wrong}销售额最低', 'table': table},
                                                 {'title': '走势', 'chart': {'kind': 'line', 'x': ['1月', '2月', '3月'],
            'y': {'额': [5, 9, 4]}}}, {'title': '谢谢'}]),
                          line('slides', op='export', path='桌面\\汇报.pdf'))
    check('标题和表格矛盾会指出来', f'by the table it is {low}' in asked[1], asked[1][:600])
    asked, _ = job.ask('把第一页的标题改对，再导出一份',
                       line('slides', steps=[dict(op='replace', find=f'{wrong}销售额最低', **{'with': f'{low}销售额最低'}),
                                             dict(op='save', path='桌面\\汇报.pptx'),
                                             dict(op='export', path='桌面\\汇报.pdf')]))
    names = sorted(p.name for p in job.out.glob('汇报*'))
    check('改完再存、再导出，还是同一个文件', names == ['汇报.pdf', '汇报.pptx'] and 'Correct this' not in asked[1]
          and not job.session.prompts, (names, asked[1][:600]))
    text = job.tool.files.do({'op': 'read', 'path': '汇报.pdf'})
    check('导出的是新内容', f'{low}销售额最低' in text and f'{wrong}销售额最低' not in text, text[:400])

    def last():
        deck = job.tool.slides.attach()
        try:
            slide = deck.Slides(deck.Slides.Count)
            return [str(slide.Shapes(i).Name) for i in range(1, slide.Shapes.Count + 1)], float(slide.Shapes('标题').Top)
        finally:
            job.tool.slides.app = None
    shapes, top = job.com.WORKER.run(last, 30)
    check('“谢谢”页和封面一个样子', '页码' not in shapes and top > 100, (shapes, top))


JOBS = {f.__name__: f for f in (analyse, month, guarded, large, folders, again)}


def main():
    if len(sys.argv) > 1:
        job = Job(sys.argv[1])
        try:
            JOBS[sys.argv[1]](job)
        finally:
            job.end()
    else:
        ROOT.mkdir(exist_ok=True)
        (ROOT / 'starting').unlink(missing_ok=True)
        env = {**os.environ, 'PYTHONIOENCODING': 'utf-8'}
        running = []
        for name in JOBS:
            if name == 'again':  # there is only one PowerPoint on a PC, and two scenarios need it
                dict(running)['month'].wait()
            running.append((name, subprocess.Popen([sys.executable, '-B', __file__, name], stdout=subprocess.PIPE,
                                                   stderr=subprocess.STDOUT, env=env)))
            time.sleep(1.5)
        for name, process in running:
            text = process.communicate()[0].decode('utf-8', 'replace')
            print(f'== {name}\n{text.strip()[-6000:]}', flush=True)
            rows.append(process.returncode == 0)
            rows.extend([True] * (text.count('\nPASS') + text.startswith('PASS') - (process.returncode == 0)))
        shutil.rmtree(ROOT, ignore_errors=True)
    print(f'{sum(rows)}/{len(rows)} RESULT', 'PASS' if rows and all(rows) else 'FAIL')
    return 0 if rows and all(rows) else 1


if __name__ == '__main__':
    sys.exit(main())
