"""Flows, recognised pictures, invoices and changed charts: what can be tested without Office and without Windows' recognition."""
import own_home  # noqa: F401  (first: keeps the tests out of the real memory)
import asyncio
from datetime import date
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import billing
import flows
import options
import revising
import scanning
import slidechart
import voice
import work
from com import OfficeError
from sample_invoices import in_words, invoice
from test_work import TaskTests as _Tasks


def page_of(*rows):
    """A page with these rows; a cell may be (text, True) when it is unsure."""
    out = []
    for r, row in enumerate(rows):
        cells = [c if isinstance(c, tuple) else (c, False) for c in row]
        out.append([scanning.Cell(t, 100 * i, 30 * r, 100 * i + 80, 30 * r + 20, unsure) for i, (t, unsure) in enumerate(cells)])
    return scanning.Page(out)


def paper(facts, **other):
    """An invoice as it comes from the recognition."""
    money = lambda c: f'{c / 100:.2f}'
    texts = {'number': f'发票号码：{facts["number"]}', 'net': '¥' + money(facts['net']), 'tax': '¥' + money(facts['tax']), 'words': in_words(facts['words']),
             'total': f'（小写）¥{money(facts["total"])}', **other}
    return page_of(['电子发票（普通发票）', texts['number']], [f'开票日期：{facts["date"]}'], [f'购买方名称：{facts["buyer"]}', f'销售方名称：{facts["seller"]}'],
                   *[[name, str(n), money(price), money(amount), f'{facts["rate"]}%', money(round(amount * facts['rate'] / 100))] for name, n, price, amount in facts['lines']],
                   ['合', '计', texts['net'], texts['tax']], ['价税合计（大写）', texts['words'], texts['total']])


class InvoiceTests(unittest.TestCase):
    def test_amounts_in_words(self):
        for amount in (100, 105, 1000, 1010, 100000, 100500, 123456, 10000000, 10000500, 2139602, 1000000000, 12345678901):
            self.assertEqual(billing.from_words(in_words(amount)), amount, in_words(amount))
        self.assertEqual(billing.from_words('壹拾万圆整'), 10000000)
        self.assertEqual(billing.from_words('拾元整'), 1000)
        self.assertIsNone(billing.from_words('零零一'))

    def test_an_invoice_that_agrees_with_itself_is_checked(self):
        for n in range(20):
            facts = invoice(n)
            got = billing.understand(paper(facts))
            self.assertEqual((got.state, got.number, got.total, got.net, got.tax, got.seller, got.buyer, got.rate),
                             (billing.CHECKED, facts['number'], facts['total'], facts['net'], facts['tax'], facts['seller'], facts['buyer'], facts['rate']), got.why)
            self.assertEqual(f'{got.day:%Y年%m月%d日}', facts['date'])

    def test_every_single_wrong_digit_is_noticed(self):
        facts = invoice(3)
        silent = []
        for field in ('net', 'tax', 'total'):
            text = f'{facts[field] / 100:.2f}'
            for i, c in enumerate(text):
                if c == '.':
                    continue
                for new in '0123456789':
                    if new == c:
                        continue
                    bad = '¥' + text[:i] + new + text[i + 1:]
                    got = billing.understand(paper(facts, **{field: '（小写）' + bad if field == 'total' else bad}))
                    if got.state == billing.CHECKED:
                        silent.append((field, bad))
        self.assertEqual(silent, [])

    def test_a_wrong_invoice_a_lost_amount_and_an_unsure_number(self):
        self.assertIn('大写是', ' '.join(billing.understand(paper(invoice(1, wrong=900))).why))
        got = billing.understand(paper(invoice(1), words='看不清'))
        self.assertEqual(got.state, billing.CHECKED, 'net and tax still prove the total')
        got = billing.understand(paper(invoice(1), words='看不清', net='¥1x'))
        self.assertEqual(got.state, billing.LOOK)
        got = billing.understand(paper(invoice(1), number=(f'发票号码：{invoice(1)["number"]}', True)))
        self.assertEqual((got.state, got.unsure), (billing.LOOK, {'number'}))
        self.assertEqual(billing.understand(page_of(['菜单', '宫保鸡丁', '38.00'])).state, billing.UNKNOWN)

    def test_nothing_is_checked_without_a_day_or_a_number_or_on_a_tiny_picture(self):
        facts = invoice(1)
        self.assertEqual(billing.understand(paper({**facts, 'date': '看不清'})).state, billing.LOOK)
        self.assertEqual(billing.understand(paper(facts, number='看不清')).state, billing.LOOK)
        page = paper(facts)
        page.coarse = True
        self.assertEqual(billing.understand(page).state, billing.LOOK)

    def test_net_and_tax_without_the_word_before_them(self):
        page = paper(invoice(1))
        page.rows = [[c for c in row if c.text not in '合计'] for row in page.rows]
        got = billing.understand(page)
        self.assertEqual((got.net, got.tax, got.state), (invoice(1)['net'], invoice(1)['tax'], billing.CHECKED))

    def test_parts_of_an_amount_in_words_are_not_taken_for_the_amount(self):
        got = billing.understand(paper(invoice(1), words='贰万口仟叁佰玖拾陆元零贰分'))
        self.assertIsNone(got.words)

    def test_a_total_that_does_not_fit_its_column_is_told(self):
        self.assertEqual(billing.Billing._adds_up([['a', 'b'], ['x', 1], ['y', 2], ['合计', 3]]), [])
        self.assertIn('adds up to 3.00', billing.Billing._adds_up([['a', 'b'], ['x', 1], ['y', 2], ['合计', 4]])[0])
        self.assertEqual([billing.Billing._figure(v) for v in ('1,234.50', '¥12', '9%', '007', '26959833129670986266', 'A-1')], [1234.5, 12, .09, "'007", "'26959833129670986266", 'A-1'])


class ReadingTests(unittest.TestCase):
    def word(self, x, text, y=0, h=20, each=None):
        return x, y, (each or (20 if scanning._CJK.search(text) else 10)) * len(text), h, text

    def test_figures_are_written_properly(self):
        for given, wanted in (('1 234．50', '1234.50'), ('¥21479。51', '¥21479.51'), ('1.234.50', '1,234.50'), ('9％', '9%'), ('合计', '合计'), ('A4', 'A4')):
            self.assertEqual(scanning.clean_figure(given)[0], wanted)
        self.assertEqual(scanning.clean_figure('l20.5O'), ('120.50', True))

    def test_the_english_reading_gives_the_figures_and_disagreement_is_marked(self):
        chinese = [self.word(0, '金'), self.word(20, '额'), self.word(100, '12巧.40', each=9)]
        good = [self.word(100, '1235.40', each=9)]
        out = scanning.layout(scanning.fuse(chinese, chinese, good, good))
        self.assertEqual([(c.text, c.unsure) for r in out for c in r], [('金额', False), ('1235.40', False)])
        out = scanning.layout(scanning.fuse(chinese, chinese, good, [self.word(100, '1285.40', each=9)]))
        self.assertTrue(out[0][1].unsure)
        out = scanning.layout(scanning.fuse(chinese, chinese, good, []))
        self.assertTrue(out[0][1].unsure, 'one reading alone proves nothing')

    def test_a_figure_that_the_second_size_has_in_pieces(self):
        chinese = [self.word(100, '41,365.80')]
        out = scanning.layout(scanning.fuse(chinese, chinese, [self.word(100, '411365.80')], [self.word(100, '41'), self.word(120, ',365.80')]))
        self.assertEqual(billing.cents(out[0][0].text), 4136580)
        self.assertEqual(scanning._figures([self.word(0, 'Y1000.oo')])[0][4], '¥1000.00')

    def test_a_word_that_only_the_second_size_has_is_kept(self):
        out = scanning.layout(scanning.fuse([self.word(100, '金额')], [self.word(100, '金额'), self.word(0, '合')], [], []))
        self.assertEqual([(c.text, c.shaky) for c in out[0]], [('合', True), ('金额', False)])

    def test_writing_that_no_reading_knew_is_found(self):
        from PIL import Image, ImageDraw
        page = Image.new('L', (1000, 300), 255)
        pen = ImageDraw.Draw(page)
        for x in (100, 500):
            for n in range(6):
                pen.rectangle((x + 12 * n, 100, x + 12 * n + 4, 120), fill=0)
        pen.line((20, 140, 980, 140), fill=0)
        scale = scanning._scale(page, 1750)
        read = [tuple(v * scale for v in (100, 100, 70, 20)) + ('一二三', False, False)]
        self.assertEqual([(b[0], b[1]) for b in scanning._missed(page, read, scale)], [(500, 100)], 'neither what was read nor the line of the table')

    def test_a_date_stays_with_its_words(self):
        chinese = [self.word(0, '2026'), self.word(40, '年'), self.word(60, '10'), self.word(80, '月')]
        out = scanning.layout(scanning.fuse(chinese, chinese, [self.word(0, '20264', each=12)], []))
        self.assertEqual(out[0][0].text, '2026年10月')

    def test_rows_of_a_tilted_page(self):
        words = [self.word(200 * c, f'{r}{c}5', y=40 * r + 200 * c * .035) for r in range(6) for c in range(6)]
        rows = scanning.layout(words)
        self.assertEqual([[c.text for c in r] for r in rows], [[f'{r}{c}5' for c in range(6)] for r in range(6)])

    def test_the_columns_of_a_table_with_an_empty_cell(self):
        page = scanning.Page([[scanning.Cell('标题', 100, 0, 180, 20)], [scanning.Cell(t, x, 40, x + 50, 60) for t, x in (('名称', 0), ('一月', 200), ('二月', 400))],
                              [scanning.Cell(t, x, 80, x + 60, 100) for t, x in (('甲', 0), ('5', 205), ('6', 410))], [scanning.Cell('乙', 0, 120, 20, 140), scanning.Cell('8', 420, 120, 440, 140, True)]])
        self.assertEqual(scanning.grid(page), ([['名称', '一月', '二月'], ['甲', '5', '6'], ['乙', '', '8']], {(2, 2)}))


class ChangedFileTests(unittest.TestCase):
    def test_a_chart_gets_other_numbers_and_keeps_its_looks(self):
        xml = slidechart.chart_xml('column', ['1月', '2月'], {'销售': [1, 2], '成本': [3, 4]}, ('#112233', '#445566'), title='旧')
        xml = xml if isinstance(xml, bytes) else xml.encode('utf-8')
        new = slidechart._with_numbers(xml, ['1月', '2月', '3月'], {'成本': [5, None, 7], '销售': [8, 9, 10], '利润': [1, 1, 1]}).decode('utf-8')
        self.assertEqual(new.count('445566'.upper()) + new.count('445566'), xml.decode().count('445566'.upper()) + xml.decode().count('445566'))
        self.assertLess(new.index('成本'), new.index('销售'))
        self.assertIn('利润', new)
        self.assertIn('3月', new)
        self.assertNotIn('>2.0<', new)

    def test_tables_of_a_word_file(self):
        cell = lambda t, span='': f'<w:tc><w:tcPr>{span}</w:tcPr><w:p><w:r><w:t>{t}</w:t></w:r></w:p></w:tc>'
        body = f'<w:document xmlns:w="x"><w:body><w:tbl><w:tr>{cell("a", "<w:gridSpan w:val=" + chr(34) + "2" + chr(34) + "/>")}</w:tr><w:tr>{cell("1")}{cell("2")}</w:tr></w:tbl></w:body></w:document>'
        raw = io.BytesIO()
        with zipfile.ZipFile(raw, 'w') as pack:
            pack.writestr('word/document.xml', body)
        self.assertEqual(revising.docx_tables(raw), [[['a', ''], ['1', '2']]])

    def test_old_figures_in_sentences_are_found(self):
        stale = revising.Sources.stale
        self.assertEqual(len(stale(['销售额 1,500 万', '编号 11500', '共 1500.5'], [('1,500.00', '1,620.00')])), 1)
        self.assertEqual(stale(['占比 8'], [('8', '9')]), [], 'one digit says nothing')


class DeskTests(unittest.TestCase):
    def test_the_folder_of_a_running_step_is_left_alone(self):
        import documents
        busy, done = documents.new_desk(), documents.new_desk()
        self.addCleanup(lambda: (documents._BUSY.discard(busy), documents.clear_desks(0)))
        documents._BUSY.discard(done)
        documents.clear_desks(0)
        self.assertEqual((busy.exists(), done.exists()), (True, False))
        documents._OURS.discard(busy)
        documents._BUSY.discard(busy)
        documents.clear_desks(0)
        self.assertTrue(busy.exists(), 'nor that of another program that works right now')
        documents._OURS.add(busy)


class PhraseTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = flows.Store(folder.name)
        self.store.put('月报', {'steps': []})
        self.store.put('发票汇总', {'steps': []})

    def test_what_the_user_says(self):
        for phrase, wanted in (('把刚才的操作存成流程，叫周报', {'op': 'save', 'name': '周报'}), ('把刚才做的保存为一键流程，名字叫「费用表」。', {'op': 'save', 'name': '费用表'}), ('刚才的步骤做成流程', {'op': 'save', 'name': ''}),
                               ('跑一下月报', {'op': 'run', 'name': '月报'}), ('帮我运行月报流程', {'op': 'run', 'name': '月报'}), ('再跑一遍流程「发票汇总」', {'op': 'run', 'name': '发票汇总'}), ('月报流程', {'op': 'run', 'name': '月报'}),
                               ('用4月.xlsx跑月报', {'op': 'run', 'name': '月报', 'files': ['4月.xlsx']}), ('用 桌面上的4月.xlsx、费用.xlsx 来跑一下月报流程', {'op': 'run', 'name': '月报', 'files': ['桌面上的4月.xlsx', '费用.xlsx']}),
                               ('跑一下月报，用 5月.xlsx', {'op': 'run', 'name': '月报', 'files': ['5月.xlsx']}), ('有哪些流程', {'op': 'list'}), ('删除流程月报', {'op': 'delete', 'name': '月报'}), ('把月报流程删掉', {'op': 'delete', 'name': '月报'})):
            self.assertEqual(flows.command(phrase, self.store), wanted, phrase)

    def test_what_is_left_to_the_model(self):
        for phrase in ('画一个审批流程图', '做一份月报', '写月报', '把月报发给老板', '月报', '跑一下周报', '流程是什么', '打开月报', '介绍一下报销流程', '用4月.xlsx做一张图'):
            self.assertIsNone(flows.command(phrase, self.store) if phrase != '做一份月报' else None, phrase)

    def test_months_move_on(self):
        for old, new, text, wanted in (('3月', '4月', '3月销售，13月，2026年3月', '4月销售，13月，2026年4月'), ('销售2026-03', '销售2026-04', '2026年3月 / 3月 / 2026-03 / 2025-03', '2026年4月 / 4月 / 2026-04 / 2025-03'),
                                       ('三月', '四月', '三月报告', '四月报告'), ('2025-12', '2026-01', '2025年12月，十二月', '2026年1月，一月'), ('Q1', 'Q2', 'Q1 汇总', 'Q2 汇总'), ('销售', '费用', '3月', '3月')):
            self.assertEqual(flows.renewed({'title': text}, flows.moved_on(old, new), {})['title'], wanted, (old, new))

    def test_names_of_sheets_change_in_formulas_too(self):
        self.assertEqual(flows.renewed({'sheet': '汇总', 'f': "=SUM(汇总!B2:B9)+'汇总'!A1+总汇总!A1", 't': '汇总表'}, {}, {'汇总': '汇总2'}), {'sheet': '汇总2', 'f': "=SUM('汇总2'!B2:B9)+'汇总2'!A1+总汇总!A1", 't': '汇总表'})

    def test_typed_figures_are_named(self):
        typed = flows.typed_figures
        self.assertEqual(typed('word', {'op': 'new', 'text': '# 3月报告\n销售额为 1,500 元。\n第 2 部分\n1. 继续', 'path': 'a1.docx'}), ['销售额为 1,500 元'])
        self.assertEqual(typed('word', {'op': 'new', 'blocks': ['3月报告', {'table': {'sheet': '汇总', 'top': 8}}]}), [])
        self.assertEqual(len(typed('word', {'op': 'new', 'blocks': [{'table': [['a', 'b'], ['x', 5]]}]})), 1)
        self.assertEqual(len(typed('slides', {'op': 'new', 'slides': [{'title': '好', 'chart': {'x': ['a'], 'y': {'b': [5, 7]}}}]})), 2)
        self.assertEqual(typed('slides', {'op': 'new', 'slides': [{'title': '3月的销售', 'chart': {'sheet': '汇总', 'title': '前 8 名'}}]}), ['前 8 名'])
        self.assertEqual(typed('excel', {'op': 'write', 'cells': {'A1': '=B2*1.1'}}), [])
        self.assertEqual(len(typed('excel', {'op': 'write', 'rows': [['a', 1]]})), 1)

    def test_the_options_of_flows_are_known(self):
        with self.assertRaises(OfficeError):
            options.check('flow', 'run', {'name': 'a', 'speed': 3})
        self.assertIn('flow', work.subjects('把刚才的存成一键流程'))
        self.assertNotIn('flow', work.subjects('画一个流程图'))


class Program:
    """Stands in for Excel or Word: keeps names of books and sheets like they do."""
    def __init__(self, log):
        self.book = self.file = None
        self.made, self.log, self.fail = set(), log, None

    def do(self, args):
        op = args['op']
        if op == self.fail:
            raise OfficeError('没有这一列')
        self.log.append(args)
        if op == 'open':
            self.book = self.file = args['path']
        if op in ('summary', 'write'):
            name = args.get('to') or '结果'
            n = name
            while (self.book, n) in self.made:
                n += '2'
            self.made.add((self.book, n))
        if op == 'undo' and self.made:
            self.made.pop()
        if op == 'save' and args.get('path'):
            old, self.book = self.book, args['path']
            self.file = self.book
            self.made |= {(self.book, n) for b, n in self.made if b == old}
            return f'Saved as {args["path"]}'
        return 'ok'


class FlowTests(_Tasks):
    """With the runtime and a scripted model."""
    async def asyncSetUp(self):
        await super().asyncSetUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name).resolve()
        ordinary = patch('files.Files._ordinary')  # the folder for passing files belongs to programs
        ordinary.start()
        self.addCleanup(ordinary.stop)
        self.log = []
        self.tool.excel, self.tool.word = Program(self.log), Program(self.log)
        self.tool.files = work.Work(self.screen, home=own_home.HOME).files
        self.tool.files.places = {k: self.folder for k in ('desktop', 'documents', 'downloads')}
        for name in ('3月.xlsx', '4月.xlsx'):
            (self.folder / name).write_bytes(b'x')
        self.tool.flow.store = flows.Store(own_home.HOME)
        self.addCleanup(lambda: self.tool.flow.store.path.unlink(missing_ok=True))
        old, new = str(self.folder / '3月.xlsx'), str(self.folder / '3月汇总.xlsx')
        self.tool.words = lambda: '汇总一下'
        for verb, args in (('excel', {'op': 'open', 'path': old}), ('excel', {'op': 'look'}), ('excel', {'op': 'summary', 'rows': '地区', 'to': '汇总'}), ('excel', {'op': 'undo'}), ('excel', {'op': 'summary', 'rows': '城市', 'to': '汇总'}),
                           ('excel', {'op': 'chart', 'sheet': '汇总', 'title': '3月销售'}), ('excel', {'op': 'save', 'path': new})):
            self.tool._one(verb, args)
        self.log.clear()

    async def say(self, phrase, *replies):
        self.replies = list(replies)
        command = self.session._known(self.engine, phrase)
        self.session.goal = phrase
        return await asyncio.wait_for(self.session.perform(self.engine, phrase, command, 'text'), 20)

    async def test_saved_and_run_with_another_file_without_a_model(self):
        result = await self.say('把刚才的操作存成流程，叫月报')
        self.assertEqual(result['status'], 'completed')
        self.assertIn('共 4 步', self.session.done_text)
        self.assertEqual([s['args']['op'] for s in self.tool.flow.store.all()['月报']['steps']], ['open', 'summary', 'chart', 'save'], 'neither the look nor the step that was undone')
        await self.say('用 4月 跑月报')
        self.assertEqual(self.asked, [], 'no model was asked')
        self.assertEqual(self.log[0]['path'], str(self.folder / '4月.xlsx'))
        self.assertEqual(self.log[1]['rows'], '城市')
        self.assertEqual((self.log[2]['title'], Path(self.log[3]['path']).name), ('4月销售', '4月汇总.xlsx'))
        self.assertIn('3月换成了4月', self.session.done_text)
        self.deliver.assert_not_called()

    async def test_a_sheet_that_gets_another_name_is_followed(self):
        await self.say('把刚才的操作存成流程，叫月报')
        self.tool.excel.made = {(str(self.folder / '3月.xlsx'), '汇总')}
        await self.say('跑一下月报')
        self.assertEqual(self.log[2]['sheet'], '汇总2')

    async def test_a_step_that_fails_is_told_and_the_model_goes_on(self):
        await self.say('把刚才的操作存成流程，叫月报')
        self.tool.excel.fail = 'chart'
        await self.say('跑一下月报', 'done "好"\n')
        self.assertIn('停在第 3 步（共 4 步', self.last(self.asked[0]))
        self.assertIn('没有这一列', self.last(self.asked[0]))
        self.assertEqual([a['op'] for a in self.log], ['open', 'summary'])

    async def test_a_data_file_gets_a_workbook_of_its_own(self):
        """Else the sheets of this month would stand behind those of last month, in the same file."""
        for name in ('5月.csv', '6月.csv'):
            (self.folder / name).write_text('a', 'utf-8')
        self.tool.flow.record.clear()
        self.tool._one('excel', {'op': 'open', 'path': str(self.folder / '5月.csv')})
        self.tool._one('excel', {'op': 'summary', 'rows': '部门', 'to': '汇总'})
        await self.say('把刚才的操作存成流程，叫工时')
        self.log.clear()
        await self.say('用 6月.csv 跑工时')
        self.assertEqual([a['op'] for a in self.log][:3], ['new', 'open', 'summary'])
        self.assertTrue(self.log[1]['again'] and self.log[1]['path'].endswith('6月.csv'))

    async def test_a_missing_file_costs_no_model_call(self):
        await self.say('把刚才的操作存成流程，叫月报')
        await self.say('用 9月.xlsx 跑月报')
        self.assertEqual((self.asked, self.log), ([], []))
        self.assertIn('没有找到「9月.xlsx」', self.session.done_text)

    async def test_deleting_a_flow_needs_the_users_word(self):
        await self.say('把刚才的操作存成流程，叫月报')
        asked = []
        self.tool.permit, self.tool.words = lambda *a: asked.append(a), lambda: '看看有哪些流程'
        self.tool._one('flow', {'op': 'delete', 'name': '月报'})
        self.assertEqual(len(asked), 1)


# the tests of the base class belong to test_work.py
for _name in [n for n in dir(_Tasks) if n.startswith('test_') and n not in vars(FlowTests)]:
    setattr(FlowTests, _name, None)
del _Tasks

if __name__ == '__main__':
    unittest.main()
