"""Documents that exist already, in the real Word and PowerPoint: tracked changes, comments, two versions, the company's look,
single charts and figures that are brought up to date.

Run: python -B test/live_documents.py            all scenarios side by side
     python -B test/live_documents.py revise     one of them
"""
import live_reshape
from live_reshape import check


def text(doc):
    return str(doc.Content.Text)


CONTRACT = """# 采购合同
甲方：东方公司。乙方：瑞丰物流有限公司。
## 第一条 价款
合同总价为人民币 128,000 元，分三期支付。
## 第二条 交货
乙方应于 2026 年 3 月 31 日前交货。逾期每日支付违约金 0.5%。
## 第三条 其他
本合同一式两份。"""


def revise(job):
    """Tracked changes and comments in a contract."""
    job.run('word', 'new', text=CONTRACT, path='桌面\\合同.docx')
    told = job.run('word', 'replace', pairs={'128,000': '118,000', '一式两份': '一式四份'}, track=True)
    check('replacing is tracked', 'tracked' in told and job.word(lambda d: d.Revisions.Count) == 4, told)
    told = job.run('word', 'changes')
    check('old and new stand together, figures are marked', '"128,000" → "118,000" [FIGURES]' in told and '2 tracked changes' in told, told)
    again = job.run('word', 'replace', find='128,000', **{'with': '1'}, track=True)
    check('words that are deleted already are not replaced again', '"128,000" 0×' in again, again)
    told = job.run('word', 'changes', accept=[1, 2])
    check('the first change is taken over', '118,000' in job.word(text) and '128,000' not in job.word(text) and job.word(lambda d: d.Revisions.Count) == 2, told)
    told = job.run('word', 'changes', reject='all')
    check('the other one is turned down', '一式两份' in job.word(text) and '四份' not in job.word(text) and job.word(lambda d: d.Revisions.Count) == 0, told)
    check('tracking is off again', not job.word(lambda d: d.TrackRevisions))
    told = job.run('word', 'comment', comments=[{'on': '违约金 0.5%', 'text': '比例偏高，建议 0.1%'}, {'on': '分三期支付', 'text': '请写明每期日期'}])
    check('two comments at their places', '2 comments added' in told and job.word(lambda d: sorted(str(d.Comments(n).Scope.Text) for n in (1, 2))) == ['分三期支付', '违约金 0.5%'], told)
    before = job.word(lambda d: d.Comments.Count)
    told = job.run('word', 'comment', comments=[{'on': '一式两份', 'text': 'x'}, {'on': '没有这句话', 'text': 'y'}])
    check('one place is missing: no comment at all', 'REFUSED' in told and job.word(lambda d: d.Comments.Count) == before, told)
    told = job.run('word', 'comment')
    check('comments are listed', '比例偏高' in told and 'on "分三期支付"' in told, told)
    told = job.run('word', 'comment', reply=1, text='同意', done=[2])
    check('an answer and a done mark', '同意' in job.run('word', 'comment') and '(done)' in job.run('word', 'comment'), told)
    job.run('word', 'replace', find='东方公司', **{'with': '西方公司'})
    job.run('word', 'undo')
    check('undo', '东方公司' in job.word(text))


def versions(job):
    """Two versions of a contract."""
    job.run('word', 'new', text=CONTRACT, path='桌面\\旧版.docx')
    new = CONTRACT.replace('128,000', '182,000').replace('3 月 31 日', '4 月 15 日').replace('本合同一式两份。', '本合同一式两份，双方各执一份。').replace('瑞丰物流有限公司', '瑞丰物流股份有限公司')
    job.run('word', 'new', text=new, path='桌面\\新版.docx')
    told = job.run('word', 'compare', path='桌面\\旧版.docx', **{'with': '桌面\\新版.docx'})
    check('the price, the date, the name and the sentence are told', all(w in told for w in ('182,000', '128,000', '15', '股份', '双方各执一份')), told)
    check('a changed date is told as a whole sentence', '"乙方应于 2026 年 3 月 31 日前交货。" → "乙方应于 2026 年 4 月 15 日前交货。"' in told, told)
    check('the words before a change are those of the new version', '年 34 月' not in told, told)
    lines = told.split('\n')
    check('figures come first', '[FIGURES]' in lines[1] and '双方各执一份' not in ' '.join(lines[1:3]), told)
    check('the new document shows them as tracked changes', job.word(lambda d: d.Revisions.Count) >= 6, told)
    job.word(lambda d: d.Revisions.AcceptAll())
    got = job.word(text)
    check('all accepted, it is the new version', all(w in got for w in ('182,000', '4 月 15 日', '双方各执一份')) and '128,000' not in got, got)
    check('the files are unchanged', '128,000' in job.run('files', 'read', path='桌面\\旧版.docx') and '182,000' in job.run('files', 'read', path='桌面\\新版.docx'))
    told = job.run('word', 'compare', path='桌面\\旧版.docx', **{'with': '桌面\\旧版.docx'})
    check('REFUSED for the same file', 'REFUSED' in told)


def company(job):
    """The company's look: for a new document, for an old one, and header and footer alone."""
    def make(doc):
        style = doc.Styles(-1).Font
        style.NameFarEast, style.Name, style.Size = '楷体', '楷体', 13
        doc.Styles(-2).Font.NameFarEast = doc.Styles(-2).Font.Name = '黑体'
        doc.Styles(-2).Font.Size, doc.Styles(-2).Font.Color = 20, 0x0000C0
        doc.Sections(1).Headers(1).Range.Text = '东方集团内部文件'
        doc.PageSetup.LeftMargin = 100
        doc.Content.Text = '编号：{{编号}}\r{{正文}}\r签发：办公室'
    job.run('word', 'new', text='x')
    job.word(make)
    job.run('word', 'save', path='桌面\\公司模板.docx')
    told = job.run('word', 'new', template='桌面\\公司模板.docx', text='# 情况\n本月完成 12 项。\n\n| 项目 | 数量 |\n|---|---|\n| 甲 | 12 |\n\n# 计划\n下月继续。', values={'编号': 'DF-07'}, path='桌面\\通报.docx')
    got = job.word(text)
    check('the text stands where the template wants it', got.index('DF-07') < got.index('情况') < got.index('下月继续') < got.index('签发') and '{{' not in got, (told, got))
    looks = job.word(lambda d: (str(d.Sections(1).Headers(1).Range.Text).strip(), float(d.PageSetup.LeftMargin),
                                [(str(p.Range.Font.NameFarEast), float(p.Range.Font.Size)) for p in (d.Paragraphs(n) for n in range(1, d.Paragraphs.Count + 1)) if str(p.Range.Text).startswith(('情况', '本月'))], d.Tables.Count))
    check('fonts, header and margins are those of the template', looks == ('东方集团内部文件', 100.0, [('黑体', 20.0), ('楷体', 13.0)], 1), looks)
    check('the template is unchanged', '{{正文}}' in job.run('files', 'read', path='桌面\\公司模板.docx'))
    told = job.run('word', 'fill', template='桌面\\公司模板.docx', rows=[{'编号': 'DF-08', '正文': '# 情况\n如下：\n\n| 月份 | 数量 |\n| --- | --- |\n| 1月 | 12 |'}], name='月报', to='桌面')
    got = job.word(text)
    check('a text with a table in "fill" becomes a real table', job.word(lambda d: d.Tables.Count) == 1 and 'DF-08' in got and '签发' in got and '| ---' not in got and (job.out / '月报.docx').exists(), (told, got))
    told = job.run('word', 'fill', template='桌面\\公司模板.docx', rows=[{'编号': n, '正文': '| a | b |\n| --- | --- |\n| 1 | 2 |'} for n in ('1', '2')], to='桌面')
    check('REFUSED for several at once', 'REFUSED' in told and '"op":"new"' in told, told)
    told = job.run('word', 'fill', template='桌面\\公司模板.docx', rows=[{'编号': 'DF-09', '正文': '一句话。'}], name='短文', to='桌面')
    check('a plain value is filled in as before', 'Made 1 documents' in told, told)
    job.run('word', 'open', path='桌面\\短文.docx')
    job.run('word', 'replace', find='一句话', **{'with': '两句话'})
    asked = len(getattr(job, 'prompts', ()))
    told = job.run('word', 'save')
    check('saving a document made here needs no question', told.startswith('Saved') or 'Saved ' in told, told)
    check('and none was asked', len(getattr(job, 'prompts', ())) == asked)
    job.run('word', 'new', text='# 旧文\n一段话。', path='桌面\\旧文.docx')
    told = job.run('word', 'format', like='桌面\\公司模板.docx')
    looks = job.word(lambda d: (str(d.Sections(1).Headers(1).Range.Text).strip(), [(str(p.Range.Font.NameFarEast), float(p.Range.Font.Size)) for p in (d.Paragraphs(1), d.Paragraphs(2))]))
    check('an old document takes the looks over', looks == ('东方集团内部文件', [('黑体', 20.0), ('楷体', 13.0)]) and '一段话' in job.word(text), (looks, told))
    told = job.run('word', 'page', header='二〇二六年度', footer='第 {page} 页 共 {pages} 页', margins=2)
    foot = job.word(lambda d: (str(d.Sections(1).Headers(1).Range.Text).strip(), ' '.join(str(d.Sections(1).Footers(1).Range.Text).split()), d.Sections(1).Footers(1).Range.Fields.Count, round(float(d.PageSetup.TopMargin))))
    check('header, footer with page numbers, margins', foot[0] == '二〇二六年度' and foot[1] == '第 1 页 共 1 页' and foot[2] == 2 and foot[3] == 57, (foot, told))


def refresh(job):
    """Next month's figures go into the same report."""
    rows = [['月份', '销售额', '成本'], ['1月', 1200, 800], ['2月', 1350.5, 900], ['3月', 1500, 950]]
    job.do('new', sheet='汇总')
    job.do('write', at='A1', sheet='汇总', rows=rows)
    job.do('chart', sheet='汇总', kind='column', x='月份', y=['销售额:sum'], title='每月销售')
    job.do('save', path='桌面\\三月.xlsx')
    told = job.run('word', 'new', blocks=['# 报告', '三月销售额为 1,500，创新高。', {'table': {'sheet': '汇总'}}, {'chart': '每月销售'}], path='桌面\\报告.docx')
    check('the report holds the table and the chart', 'REFUSED' not in told and job.word(lambda d: (d.Tables.Count, d.InlineShapes.Count)) == (1, 1), told)
    check('it does not say which folder the figures came from', '\\' not in job.word(lambda d: str(d.Tables(1).Descr)), job.word(lambda d: str(d.Tables(1).Descr)))
    job.do('write', sheet='汇总', cells={'B4': 1620, 'A5': '4月', 'B5': 1700, 'C5': 1000}, overwrite=True)
    told = job.run('word', 'update')
    cells = job.word(lambda d: [str(c.Range.Text).strip('\r\x07') for c in d.Tables(1).Range.Cells])
    check('the table has the new figures and the new row', cells[9:15] == ['3月', '1,620.00', '950', '4月', '1,700.00', '1,000'], (cells, told))
    check('the old figure in the text is told', 'Correct this now' in told and '1,500' in told.split('Correct this now')[1], told)
    check('the chart is still there', job.word(lambda d: d.InlineShapes.Count) == 1)
    told = job.run('word', 'new', blocks=[{'table': {'file': '桌面\\报告.docx', 'table': 1}}])
    check('a table of another document, exactly', job.word(lambda d: str(d.Tables(1).Cell(4, 2).Range.Text)).startswith('1,500'), told)


def deck(job):
    """Slides on the company's template, one chart changed, all figures brought up to date, undo."""
    job.do('new', sheet='汇总')
    job.do('write', at='A1', sheet='汇总', rows=[['月份', '销售额', '成本'], ['1月', 1200, 800], ['2月', 1350.5, 900], ['3月', 1500, 950], ['合计', 4050.5, 2650]])
    job.do('chart', sheet='汇总', kind='line', x='月份', y=['成本:sum'], title='成本走势')
    job.do('save', path='桌面\\三月.xlsx')
    job.run('slides', 'new', title='样板', slides=[{'title': '旧页', 'bullets': ['a']}])

    def dark(d):
        d.SlideMaster.Background.Fill.Solid()
        d.SlideMaster.Background.Fill.ForeColor.RGB = 0x402010
        for i, c in enumerate((0x00C0FF, 0x50B000, 0x3060F0, 0xD09000, 0x9040A0, 0x60C0C0)):
            d.SlideMaster.Theme.ThemeColorScheme(5 + i).RGB = c
    job.slides(dark)
    job.run('slides', 'save', path='桌面\\公司模板.pptx')
    told = job.run('slides', 'new', template='桌面\\公司模板.pptx', title='季度汇报', subtitle='销售部', path='桌面\\汇报.pptx', slides=[
        {'title': '三月销售额 1,500，为本季最高', 'bullets': ['销售额逐月上升', '三月为 1,500'], 'chart': {'kind': 'column', 'sheet': '汇总', 'x': '月份', 'y': ['销售额', '成本'], 'title': '销售和成本'}},
        {'title': '明细', 'table': {'sheet': '汇总'}}, {'title': '成本平稳', 'chart': '成本走势'}, {'section': '下一步'}])
    check('five slides on the template', 'REFUSED' not in told and job.slides(lambda d: d.Slides.Count) == 5, told)
    look = job.slides(lambda d: (int(d.Slides(2).Background.Fill.ForeColor.RGB), str(d.Slides(1).Shapes.Title.TextFrame.TextRange.Text), any('旧页' in ' '.join(job.tool.slides._texts(d.Slides(i))) for i in range(1, 6))))
    check('its background, its title place, none of its old slides', look == (0x402010, '季度汇报', False), look)

    def ink(d):
        box = next(s for s in (d.Slides(2).Shapes(n) for n in range(1, d.Slides(2).Shapes.Count + 1)) if s.Name == '要点')
        return int(box.TextFrame.TextRange.Font.Color.RGB)
    check('light text on the dark background', job.slides(ink) == 0xF5F5F5, hex(job.slides(ink)))

    def chart(d, at=2):
        shape = next(s for s in (d.Slides(at).Shapes(n) for n in range(1, d.Slides(at).Shapes.Count + 1)) if s.HasChart)
        return job.tool.slides._shown_chart(shape.Chart), (round(float(shape.Left)), round(float(shape.Top)), round(float(shape.Width))), int(shape.Chart.SeriesCollection(1).Format.Fill.ForeColor.RGB)
    first = job.slides(chart)
    check('the chart has the figures of the sheet, without its total', first[0] == (['1月', '2月', '3月'], {'销售额': [1200, 1350.5, 1500], '成本': [800, 900, 950]}), first)
    check('and the colours of the template', first[2] == 0x00C0FF, hex(first[2]))
    told = job.run('slides', 'chart', slide=2, values={'销售额': {'2月': 1400}}, title='销售与成本（万元）')
    now = job.slides(chart)
    check('one number is changed, place and colour stay', now[0][1]['销售额'] == [1200, 1400, 1500] and now[1:] == first[1:] and job.slides(lambda d: d.Slides.Count) == 5, (now, first, told))
    check('REFUSED for a month that is not there', 'REFUSED' in job.run('slides', 'chart', slide=2, values={'销售额': {'9月': 1}}))
    job.run('slides', 'undo')
    check('undo brings the old chart back', job.slides(chart)[0] == first[0] and job.slides(lambda d: d.Slides.Count) == 5, job.slides(chart))
    job.do('write', sheet='汇总', cells={'B4': 1620, 'C4': 990}, overwrite=True)
    job.do('save')
    told = job.run('slides', 'update')
    now = job.slides(chart)
    check('all figures are those of the workbook', now[0][1] == {'销售额': [1200, 1350.5, 1620], '成本': [800, 900, 990]} and now[1:] == first[1:], (now, told))
    check('the table too', any('1,620' in t for t in job.slides(lambda d: job.tool.slides._texts(d.Slides(3)))), job.slides(lambda d: job.tool.slides._texts(d.Slides(3))))
    check('the title with the old figure is told', 'Correct this now' in told and 'slide 2' in told.split('Correct this now')[1] and '1,500' in told.split('Correct this now')[1], told)
    check('nothing left to do the second time', 'already' in job.run('slides', 'update') or 'picture' in job.run('slides', 'update'))
    job.run('slides', 'replace', find='下一步', **{'with': '后续'})
    job.run('slides', 'undo')
    check('undo of a replacement', '下一步' in ' '.join(job.slides(lambda d: job.tool.slides._texts(d.Slides(5)))), job.run('slides', 'look'))
    job.slides(lambda d: d.Save())
    from pathlib import Path
    import zipfile
    with zipfile.ZipFile(job.out / '汇报.pptx') as pack:
        words = ' '.join(pack.read(n).decode('utf-8', 'ignore') for n in pack.namelist() if n.endswith('.xml'))
    check('the file holds no path of this computer', str(Path.home().name) not in words and 'live-documents-out' not in words)


if __name__ == '__main__':
    live_reshape.main({f.__name__: f for f in (revise, versions, company, refresh, deck)}, __file__)
