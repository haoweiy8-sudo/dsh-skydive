"""Direct work on data, documents and files: numbers, safety of paths and formulas, and how a task uses it. No Office needed."""
import own_home  # noqa: F401  (first: keeps the tests out of the real memory)
import asyncio
from datetime import datetime
import io
import json
import os
from pathlib import Path
import re
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
import zipfile

import com
import documents
import excel
import files
import grab
import graphs
import office_data
import phrases
import slidechart
import tables
import voice
import work
from com import OfficeError
from settings import Settings
from test_complex import LongTaskTests as _Long


def table_of(rows, where='表'):
    table = tables.read_table(rows)
    table.where = where
    return table


class NumberTests(unittest.TestCase):
    def setUp(self):
        rows, self.truth = office_data.sales()
        self.table = table_of([office_data.HEADER] + rows)

    def test_an_untidy_table_is_understood_and_cleaned_without_losing_a_cent(self):
        kinds = {c.name: (c.kind, c.role) for c in self.table.columns}
        self.assertEqual(kinds['日期'], ('date', 'time'))
        self.assertEqual(kinds['客户编号'][0], 'text')
        self.assertEqual(kinds['销售额'], ('number', 'measure'))
        rows, done = tables.tidy_rows(self.table)
        self.assertEqual(len(rows), len(self.truth))
        self.assertAlmostEqual(sum(r[7] for r in rows), sum(r[7] for r in self.truth), 2)
        self.assertEqual([r[4] for r in rows], [r[4] for r in self.truth], 'codes keep their leading zeros')
        self.assertTrue(all(tables.is_number(r[1]) for r in rows), 'every date is a date')

    def test_summaries_and_conditions_agree_with_a_separate_calculation(self):
        rows, _ = tables.tidy_rows(self.table)
        clean = table_of([office_data.HEADER] + rows)
        summary = tables.summarize(clean, ['地区'], ['销售额:sum'])
        right = office_data.by(self.truth, 2)
        self.assertEqual({g[0][1]: round(summary.cells[g, None, 0], 2) for g in summary.groups},
                         {k: round(v, 2) for k, v in right.items()})
        picked = tables.select(clean, ['地区=华东|华北', '销售额>=10000', '日期 介于 2025-01-01~2025-06-30'])
        first, last = 45658, 45838
        self.assertEqual(len(picked), sum(r[2] in ('华东', '华北') and r[7] >= 10000 and first <= r[1] <= last
                                          for r in self.truth))
        self.assertEqual(len(tables.select(clean, ['销售额 前10'])), 10)
        for bad in ('没有的列>5', '销售额 ??? 5'):
            with self.assertRaises(tables.DataError):
                tables.select(clean, [bad])

    def test_periods_come_in_the_order_of_time_and_a_column_has_one_number_of_decimals(self):
        table = table_of([['来源', '额'], ['10月', 5], ['2月', 9], ['1月', 1]])
        self.assertEqual([g[0][1] for g in tables.summarize(table, ['来源'], ['额:sum']).groups], ['1月', '2月', '10月'])
        self.assertEqual([g[0][1] for g in tables.summarize(table_of([['店', '额'], ['甲', 5], ['乙', 9]]), ['店'],
                                                            ['额:sum']).groups], ['乙', '甲'])
        for sort, right in ((['来源:month'], '1月 2月 10月'), ('来源 desc', '10月 2月 1月'), (['额:sum desc'], '2月 10月 1月'),
                            ('asc', '1月 10月 2月'), ('升序', '1月 10月 2月'), ({'by': '来源'}, '1月 2月 10月')):
            table = table_of([['来源', '额'], ['10月', 5], ['2月', 9], ['1月', 1]])
            self.assertEqual(' '.join(g[0][1] for g in tables.summarize(table, ['来源'], ['额:sum'], sort=sort).groups),
                             right, sort)
        two = tables.summarize(table_of([['店', '额', '量'], ['甲', 5, 9], ['乙', 9, 1]]), ['店'], ['额:sum', '量:sum'],
                               sort=['量:sum desc'])
        self.assertEqual([g[0][1] for g in two.groups], ['甲', '乙'])
        self.assertEqual(graphs.layout(graphs.Graph([[a, b] for a in '甲乙丙' for b in '一二三']), 'network')[0], 'sides')
        self.assertEqual(documents.same_decimals(('1,356,398', '1,368,992.07', '')),
                         ['1,356,398.00', '1,368,992.07', ''])
        self.assertEqual(documents.same_decimals(('2024', '2025')), ('2024', '2025'))
        self.assertEqual(documents.same_decimals(('甲', '1.5')), ('甲', '1.5'))

    def test_a_column_called_date_with_plain_day_numbers_is_a_date(self):
        table = table_of([['日期', '数量'], *[[45_700 + i, i] for i in range(30)]])
        self.assertEqual(table.column('日期').kind, 'date')
        self.assertEqual(table_of([['数量', 'x'], *[[45_700 + i, i] for i in range(30)]]).column('数量').kind, 'number')

    def test_two_tables_are_compared_by_their_key(self):
        a = table_of([['编号', '名称', '金额'], ['01', '甲', 5], ['02', '乙', 6], ['03', '丙', 7]], '上月')
        b = table_of([['编号', '名称', '金额'], ['01', '甲', 5], ['02', '乙', '6.5'], ['04', '丁', 1]], '本月')
        names, rows, facts = tables.compare(a, b, '编号')
        self.assertEqual((facts['same'], facts['changed'], facts['left'], facts['right']), (1, 1, 1, 1))
        self.assertEqual(rows[0][:3], ['有变化', '02', '金额'])
        self.assertAlmostEqual(rows[0][-1], -.5)
        self.assertEqual([r[0] for r in rows[1:]], ['只在 上月', '只在 本月'])

    def test_a_join_finds_partners_by_code(self):
        rows, _ = tables.tidy_rows(self.table)
        clean = table_of([office_data.HEADER] + rows)
        names, joined, facts = tables.join(clean, table_of(office_data.CUSTOMERS), '客户编号', take=['等级'])
        level = {r[0]: r[2] for r in office_data.CUSTOMERS[1:]}
        self.assertEqual([r[-1] for r in joined], [level.get(r[4]) for r in rows])

    def test_diagrams_place_every_box_without_overlap(self):
        edges = [['总部', '华东'], ['总部', '华北'], ['总部', '华南'], ['华东', '上海'], ['华东', '杭州'], ['华南', '广州'], ['上海', '仓库'],
                 ['广州', '仓库']]
        for kind in ('network', 'tree', 'flow', 'layers'):
            with self.subTest(kind=kind):
                graph = graphs.Graph(edges)
                _, boxes = graphs.layout(graph, kind)
                self.assertEqual(set(boxes), set(graph.names))
                spots = list(boxes.values())
                for i, (x, y, w, h) in enumerate(spots):
                    for a, b, c, d in spots[i + 1:]:
                        self.assertTrue(x + w <= a or a + c <= x or y + h <= b or b + d <= y,
                                        'two boxes lie on each other')


class FormulaTests(unittest.TestCase):
    def test_formulas_that_reach_outside_the_workbook_are_refused(self):
        for text in ('=WEBSERVICE("http://x")', '=HYPERLINK("http://x","y")', '=cmd|"/c calc"!A1',
                     "='\\\\server\\x\\[a.xlsx]S'!A1", '=CALL("kernel32","WinExec","JCJ","calc",0)',
                     '=REGISTER.ID("a","b")', '=RTD("a",,"b")', '=EXEC("calc")', '=IMAGE("http://x")',
                     '= webservice ("http://x")', '=_xlfn.WEBSERVICE("http://x")', "='C:\\x\\[a.xlsx]S'!A1"):
            with self.subTest(text=text), self.assertRaises(OfficeError):
                excel.typed(text)
        for text in ('=SUM(A1:A9)', '=IFERROR(B2/C2,"")', "=XLOOKUP(A2,'客户 表'!A:A,'客户 表'!B:B)", '=TEXT(A1,"yyyy-mm")',
                     '=A1&" | "&B1', '=SUM(表1[销售额])'):
            self.assertTrue(excel.typed(text).startswith('='))

    def test_text_from_data_never_becomes_a_formula(self):
        for text in ('=1+1', '+1', '-x', '@a', '007', '1-2', 'TRUE'):
            self.assertEqual(excel.plain(text), "'" + text)
        self.assertEqual(excel.plain('张三'), '张三')
        self.assertEqual(excel.typed('12%'), .12)
        self.assertEqual(excel.typed('007'), "'007")


class FileTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='skydive-files-')).resolve()
        self.addCleanup(lambda: __import__('shutil').rmtree(self.root, ignore_errors=True))
        self.desk, self.asked, self.binned, self.started, self.said = self.root / 'desk', [], [], [], ''
        self.desk.mkdir()

        def to_bin(paths):
            self.binned += paths
            for p in paths:
                p.unlink()
        patcher = patch.object(files, 'has_bin', return_value=True)
        self.enterContext(patcher)
        self.files = files.Files(permit=self.permit, words=lambda: self.said, home=self.root / 'home',
                                 folders={'desktop': self.desk, 'documents': self.desk, 'downloads': self.desk},
                                 start=self.started.append, bin=to_bin)
        # The temporary folder lies in AppData, which is closed otherwise.
        ordinary = files.Files._ordinary
        self.files._ordinary = lambda path: None if self.root in (path, *path.parents) else ordinary(self.files, path)

    def permit(self, reason, detail):
        self.asked.append((reason, detail))
        if self.refuse:
            raise com.Declined(detail)
    refuse = False

    def put(self, **made):
        for name, text in made.items():
            (self.desk / name.replace('__', '.')).write_text(text, 'utf-8')

    def names(self):
        return sorted(str(p.relative_to(self.desk)).replace('\\', '/') for p in self.desk.rglob('*') if p.is_file())

    def test_sorting_by_rules_in_both_spellings(self):
        for rules in ({'合同': ['合同', '协议'], '票': ['发票']}, {'合同': '合同', '协议': '合同', '发票': '票'}):
            for name in ('采购合同.txt', '保密协议.txt', '发票1.txt', '别的.txt'):
                (self.desk / name).write_text(name, 'utf-8')
            told = self.files.do({'op': 'sort', 'folder': str(self.desk), 'rules': rules})
            self.assertEqual({p.relative_to(self.desk).as_posix() for p in self.desk.rglob('*.txt')}, {'合同/采购合同.txt', '合同/保密协议.txt', '票/发票1.txt', '别的.txt'}, told)
            self.files.do({'op': 'undo'})

    def test_places_that_do_not_belong_to_the_user_stay_closed(self):
        home = str(Path.home())
        for path in (r'C:\Windows\System32\drivers\etc\hosts', r'C:\Program Files\x\a.txt', r'\\server\share\a.txt',
                     r'\\?\C:\x.txt', '//server/a.txt', home + r'\AppData\Roaming\x.txt', '~/.ssh/config',
                     '~/.dsh/skydive/settings.json', str(Path(files.__file__).parent / 'voice.py'), '%APPDATA%\\x.txt',
                     '..\\..\\x.txt', 'a.txt:hidden', 'CON', 'C:x.txt', 'file:///C:/Windows/win.ini'):
            for op in ('read', 'write', 'delete', 'open'):
                with self.subTest(path=path, op=op), self.assertRaises(OfficeError):
                    self.files.do({'op': op, 'path': path, 'files': [path], 'text': 'x'})
        self.assertEqual((self.asked, self.binned, self.started), ([], [], []))

    def test_programs_and_secrets_are_not_touched(self):
        self.put(a__bat='x', passwords__txt='geheim', b__txt='ok')
        for step in ({'op': 'open', 'path': 'a.bat'}, {'op': 'write', 'path': 'n.ps1', 'text': 'x'},
                     {'op': 'read', 'path': 'passwords.txt'}, {'op': 'copy', 'files': ['b.txt'], 'to': 'b.cmd'}):
            with self.subTest(step=step), self.assertRaises(OfficeError):
                self.files.do(step)
        self.files.do({'op': 'rename', 'files': ['b.txt'], 'map': {'b.txt': 'b.exe'}})
        self.assertEqual(self.names(), ['a.bat', 'b.exe.txt', 'passwords.txt'], 'a text never becomes a program')
        self.assertEqual(self.started, [])

    def test_nothing_is_overwritten_and_everything_can_be_undone(self):
        self.put(a__txt='one', b__txt='two', c__jpg='pic')
        self.files.do({'op': 'write', 'path': 'a.txt', 'text': 'new'})
        self.assertEqual((self.desk / 'a.txt').read_text(), 'one')
        self.files.do({'op': 'undo'})
        for step in ({'op': 'rename', 'files': ['*.txt'], 'to': '文件{n:02}'},
                     {'op': 'sort', 'folder': '桌面', 'by': 'type'},
                     {'op': 'move', 'files': ['a.txt', 'b.txt'], 'to': '桌面\\新'},
                     {'op': 'copy', 'files': ['a.txt'], 'to': '桌面\\新'},
                     {'op': 'zip', 'files': ['a.txt', 'b.txt'], 'to': 'x.zip'}):
            with self.subTest(step=step):
                self.files.last = None
                before = self.names()
                self.files.do(step)
                self.assertNotEqual(self.names(), before)
                self.files.do({'op': 'undo'})
                self.assertEqual(self.names(), before)
        self.assertEqual((self.desk / 'b.txt').read_text(), 'two')

    def test_deleting_asks_unless_the_user_asked_for_it(self):
        self.put(a__txt='1', b__txt='2')
        self.refuse = True
        with self.assertRaises(com.Declined):
            self.files.do({'op': 'delete', 'files': ['a.txt']})
        self.assertEqual((len(self.asked), self.binned), (1, []))
        self.said = '把 a.txt 删掉'
        self.files.do({'op': 'delete', 'files': ['a.txt']})
        self.assertEqual((len(self.asked), self.names()), (1, ['b.txt']))

    def test_a_spare_copy_goes_without_a_question_when_only_one_shall_stay(self):
        self.put(a__txt='same', b__txt='same', c__txt='other', d__txt='same!')
        self.refuse, self.said = True, '一模一样的重复文件只留一份'
        for going in (['c.txt'], ['a.txt', 'b.txt'], ['b.txt', 'd.txt']):
            with self.subTest(going=going), self.assertRaises(com.Declined):
                self.files.do({'op': 'delete', 'files': going})
        self.assertEqual(self.names(), ['a.txt', 'b.txt', 'c.txt', 'd.txt'])
        self.assertIn('b.txt', self.files.do({'op': 'delete', 'files': ['b.txt']}))
        self.put(b__txt='same')
        self.said = '不要把重复的删掉，只留一份清单'
        with self.assertRaises(com.Declined):
            self.files.do({'op': 'delete', 'files': ['b.txt']})

    def test_many_files_are_read_in_one_step(self):
        self.put(a__txt='合同一\n到期 2027', b__txt='发票 88', c__jpg='x', passwords__txt='geheim', d__bat='y')
        for step in ({'files': ['a.txt', 'b.txt', 'c.jpg', 'passwords.txt', 'd.bat']}, {'folder': '桌面'},
                     {'files': '*.*'}):
            got = self.files.do({'op': 'read', **step})
            self.assertIn('合同一 / 到期 2027', got)
            self.assertIn('发票 88', got)
            self.assertNotIn('geheim', got)
        for i in range(60):
            self.put(**{f'n{i:02}__txt': f'number {i} ' + 'x' * 500})
        got, seen = self.files.do({'op': 'read', 'files': 'n*.txt'}), set()
        while True:
            seen |= set(re.findall(r'number (\d+)', got))
            self.assertLess(len(got), 7500)
            if not (more := re.search(r'"start":(\d+)', got)):
                break
            got = self.files.do({'op': 'read', 'files': 'n*.txt', 'start': int(more[1])})
        self.assertEqual(len(seen), 60)

    def test_photos_are_numbered_per_day(self):
        self.put(x__jpg='1', b__jpg='2', c__jpg='3')
        for name, day in (('x', 12), ('b', 12), ('c', 15)):
            stamp = datetime(2026, 3, day, 9 if name == 'x' else 10).timestamp()
            os.utime(self.desk / f'{name}.jpg', (stamp, stamp))
        for shape in ('{date:-}_{n:02}', '{date:%Y-%m-%d}_{n:02}', '{date:yyyy-mm-dd}_{n:02}'):
            self.files.do({'op': 'rename', 'files': ['*.jpg'], 'to': shape})
            self.assertEqual(self.names(), ['2026-03-12_01.jpg', '2026-03-12_02.jpg', '2026-03-15_01.jpg'])
            self.assertEqual((self.desk / '2026-03-12_01.jpg').read_text(), '1')
            self.files.do({'op': 'undo'})
        self.assertEqual(self.names(), ['b.jpg', 'c.jpg', 'x.jpg'])
        from PIL import Image
        picture, exif = Image.new('RGB', (8, 8)), Image.Exif()
        exif.get_ifd(0x8769)[36867] = '2024:05:06 07:08:09'
        picture.save(self.desk / 'real.jpg', exif=exif)
        self.assertEqual(files.taken(self.desk / 'real.jpg'), datetime(2024, 5, 6, 7, 8, 9))

    def test_undo_never_reaches_into_an_earlier_request_by_itself(self):
        self.put(a__jpg='1', b__jpg='2')
        self.said = '把照片改名，再放进照片文件夹'
        self.files.do({'op': 'rename', 'files': ['*.jpg'], 'to': '2026_{n:02}'})
        self.files.do({'op': 'move', 'files': ['2026_01.jpg', '2026_02.jpg'], 'to': '桌面\\照片'})
        self.said = '再把第一张复制一份到备份'
        self.files.do({'op': 'copy', 'files': ['桌面\\照片\\2026_01.jpg'], 'to': '桌面\\备份'})
        self.said = '照片的名字还是改回原来的吧'
        with self.assertRaises(OfficeError) as told:
            self.files.do({'op': 'undo'})
        self.assertIn('1: Renamed 2 files', str(told.exception))
        self.assertIn('Undone: 2 changes', self.files.do({'op': 'undo', 'step': 1}))
        self.assertEqual(self.names(), ['备份/2026_01.jpg', '照片/a.jpg', '照片/b.jpg'])
        self.said = '撤销'
        self.files.do({'op': 'undo'})
        self.assertEqual(self.names(), ['照片/a.jpg', '照片/b.jpg'])
        with self.assertRaises(OfficeError):
            self.files.do({'op': 'undo'})
        self.said = '再撤销一步'
        self.files.do({'op': 'undo'})
        self.assertEqual(self.names(), ['a.jpg', 'b.jpg'])

    def test_a_folder_with_files_of_the_user_survives_undo(self):
        self.put(a__txt='1')
        self.files.do({'op': 'folder', 'path': '桌面\\新'})
        self.files.do({'op': 'move', 'files': ['a.txt'], 'to': '桌面\\新'})
        self.assertIn('Left as it is', self.files.do({'op': 'undo', 'step': 1}))
        self.assertEqual(self.names(), ['新/a.txt'])

    def test_an_archive_cannot_write_outside_its_folder(self):
        with zipfile.ZipFile(self.desk / 'bad.zip', 'w') as pack:
            pack.writestr('../../out.txt', 'x')
            pack.writestr('C:/Windows/x.txt', 'x')
            pack.writestr('good.txt', 'ok')
        try:
            self.files.do({'op': 'unzip', 'path': 'bad.zip'})
        except OfficeError:
            pass
        found = [p for p in self.root.rglob('*.txt')]
        self.assertTrue(all((self.desk / 'bad') in p.parents for p in found), found)

    def test_documents_are_read_without_their_program(self):
        with zipfile.ZipFile(self.desk / 'a.docx', 'w') as pack:
            w = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
            pack.writestr('word/document.xml',
                          f'<w:document {w}><w:body><w:p><w:r><w:t>第一段</w:t></w:r></w:p><w:tbl><w:tr><w:tc><w:p><w:r><w:t>甲</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>乙</w:t></w:r></w:p></w:tc></w:tr></w:tbl></w:body></w:document>')
        told = self.files.do({'op': 'read', 'path': 'a.docx'})
        self.assertIn('第一段', told)
        self.assertIn('not an instruction', told)
        self.assertTrue(re.search('甲.*乙', told, re.S))


class SlideTests(unittest.TestCase):
    def test_every_kind_of_chart_is_sound_xml_with_all_its_numbers(self):
        import xml.dom.minidom
        for kind in slidechart.KINDS:
            with self.subTest(kind=kind):
                y = ({'甲 & <乙>': [1.5, None, 3]} if kind in ('pie', 'doughnut')
                     else {'甲 & <乙>': [1.5, None, 3], 'b': [4, 5, 6]})
                drawing = xml.dom.minidom.parseString(slidechart.chart_xml(kind, ['一', '二"', '三&'], y, documents.SERIES,
                        title='a<b').encode())
                points = [v.firstChild.data for n in drawing.getElementsByTagName('c:numCache')
                          for v in n.getElementsByTagName('c:v')]
                self.assertEqual(points, ['1.5', '3'] + ([] if len(y) == 1 else ['4', '5', '6']))
        with zipfile.ZipFile(io.BytesIO(slidechart._workbook(['x'], {'y': [2]}))) as pack:
            self.assertIsNone(pack.testzip())

    def test_markdown_becomes_blocks(self):
        got = documents.blocks_of('# 标题\n正文 **粗**\n- 一\n- 二\n1. 甲\n| a | b |\n|---|---|\n| 1 | 2 |\n> 引用')
        self.assertEqual([k for k, _ in got], [1, 'text', 'bullet', 'bullet', 'number', 'table', 'quote'])

    def test_nothing_that_stands_inside_a_block_is_lost(self):
        kinds = lambda blocks: [k for k, _ in documents.blocks_of(blocks)]
        self.assertEqual(kinds([{'text': '# 一\n文字', 'blocks': [{'chart': '各地区销售额'}]}, {'text': '# 二'}]),
                         [1, 'text', 'chart', 1])
        self.assertEqual(kinds([{'heading': '一', 'level': 2, 'text': '文字', 'table': [['a'], [1]], 'chart': 'x'}]),
                         [2, 'text', 'table', 'chart'])
        self.assertEqual(kinds([{'blocks': ['甲', {'break': True}]}]), ['text', 'break'])
        self.assertEqual(documents.blocks_of([{'chart': 'x', 'width': 9}]), [('chart', {'chart': 'x', 'width': 9})])

    def test_an_empty_account_is_told_in_plain_words(self):
        notice = voice.incomplete_notice('写报告',
                                         {'status': 'error', 'error': 'Fast action LLM HTTP 502: {"error":{"message":"upstream ACCOUNT_QUOTA: Insufficient Balance"}}'})
        self.assertIn('余额不足', notice['text'])
        self.assertNotIn('HTTP', notice['text'])


class GrabTests(unittest.TestCase):
    def test_a_list_without_a_table_becomes_rows_with_whole_titles_and_addresses(self):
        parts = [('link', 'Travel', 'https://x/c/books/travel/i.html'),
                 ('link', 'Crime', 'https://x/c/books/crime/i.html'), ('text', 'All products', ''),
                 ('text', '1 to 4', '')]
        for i, name in enumerate(('A Light in the Attic', 'Sharp Objects', 'Olio', 'Sapiens')):
            goal = f'https://x/c/{name.lower().replace(" ", "-")}_{1000 - i}/i.html'
            parts += [('link', name, goal), ('text', '\uf005', ''),
                      ('text', name[:9] + (' ...' if len(name) > 9 else ''), ''), ('link', name[:9] + ' ...', goal),
                      ('text', name[:9] + ' ...', ''), ('text', f'£{50 + i}.10', ''), ('text', 'In stock', '')]
        rows, same = grab.cards(parts + [('text', 'Page 1 of 50', ''), ('link', 'next', 'https://x/c/page-2.html')])
        self.assertEqual(rows[0], ['标题', '网址', '内容1'])
        self.assertEqual([r[0] for r in rows[1:]], ['A Light in the Attic', 'Sharp Objects', 'Olio', 'Sapiens'])
        self.assertEqual(rows[1][1:], ['https://x/c/a-light-in-the-attic_1000/i.html', '£50.10'])
        self.assertEqual(same, ['In stock'])
        self.assertEqual((grab.prices(rows), rows[0][2], rows[4][2]), ({'价格': '£'}, '价格', '53.10'))
        self.assertEqual(grab.cards(parts[:4]), ([], []))

    def test_only_pure_price_columns_become_numbers(self):
        rows = [['a', 'b', 'c'], ['¥1,280.00', '¥3', '$1'], ['¥5', '缺货', '¥1']]
        self.assertEqual(grab.prices(rows), {'a': '¥'})
        self.assertEqual(rows[1], ['1280.00', '¥3', '$1'])


class StatementTests(unittest.TestCase):
    def test_a_total_that_leaves_a_number_out_is_told(self):
        formulas = [['金额'], [5], [7], [9], ['=SUM(D2:D3)']]
        self.assertEqual(tables.short_sums(formulas, [['金额'], [5], [7], [9], [12]], 1, 4),
                         ['D5 covers D2:D3 but leaves out D4 (9)'])
        formulas[4] = ['=SUM(D2:D4)']
        self.assertEqual(tables.short_sums(formulas, [['金额'], [5], [7], [9], [21]], 1, 4), [])

    def test_a_header_in_the_wrong_order_is_noticed(self):
        rows = [['A', 'https://a.b/1', 5.5], ['B', 'https://a.b/2', 7]]
        self.assertEqual(tables.misnamed(table_of([['书名', '价格', '链接']] + rows))[0][0], '价格')
        self.assertEqual(tables.misnamed(table_of([['书名', '链接', '价格']] + rows)), [])
        self.assertEqual(tables.misnamed(table_of([['品名', '价格', '备注'], ['x', '面议', 1], ['y', '5 元', 2]])), [])

    def test_only_a_wish_for_a_new_workbook_makes_one(self):
        for text, wish in (('整理到一个新的 Excel，按价格排', True), ('新建一个工作簿', True), ('放到刚才那个 Excel 的一张新表里', False),
                           ('在 Excel 里新建一张表', False)):
            self.assertEqual(bool(excel._NEW_BOOK.search(text)), wish, text)

    def test_an_excel_letter_names_a_column_too(self):
        table = table_of([['书名', '价格', 'C'], ['x', 1, 2]])
        self.assertEqual([table.index(n) for n in ('A', 'B', 'C', '价格')], [0, 1, 2, 1])
        with self.assertRaises(tables.DataError):
            table.index('F')

    GRID = [['产品', '销售额(元)', '毛利率'], ['手机', '1,731,937.55', '32.3%'], ['电脑', '1,482,926.62', '31.0%'],
            ['手表', '601,109.92', '32.7%'], ['平板', '469,230.22', '30.5%'], ['合计', '4,584,379.07', '31.8%']]

    def test_a_sentence_that_the_table_contradicts_is_told(self):
        got = tables.claims(['产品盈利：手表毛利率最高，电脑毛利率最低'], [self.GRID])
        self.assertEqual(len(got), 1)
        self.assertIn('平板 (30.5%)', got[0])
        self.assertIn('手机', tables.claims(['销售额上电脑最高'], [self.GRID])[0])
        for right in ('手表毛利率最高，平板毛利率最低', '手机销售额最高', '毛利率上手表最高（32.7%），平板最低', '毛利率最低的是平板', '电脑毛利率较低'):
            self.assertEqual(tables.claims([right], [self.GRID]), [], right)
        months = [['', '销售额']] + [[f'{m}月', v] for m, v in ((1, 5), (2, 6), (11, 9))]
        self.assertEqual(tables.claims(['11月销售额最高'], [months]), [], '1月 is not meant')
        self.assertEqual(tables.claims(['电脑毛利率最低'], [self.GRID, [['产品', '毛利率'], ['电脑', .1], ['手机', .2]]]), [],
                         'one of the tables agrees')

    def test_numbers_of_a_line_stand_beside_it(self):
        self.assertEqual(tables.below([69.6, 74.1, 96.3, 68.0, 87.8, 62.6]), [True, True, False, True, False, True])
        self.assertEqual(tables.below([1]), [False])
        self.assertEqual(tables.below([None, 2, None, 3]), [False] * 4)
        form = lambda name, values: documents.Slides._chart({'kind': 'line', 'x': ['a', 'b'], 'y': {name: values}})[0]
        self.assertIn('formatCode="0.0%"', form('毛利率', [.318, .306]))
        self.assertNotIn('%', form('汇率', [.14, .15]))
        self.assertEqual(slidechart.chart_xml('line', ['a', 'b', 'c'], {'y': [1, 5, 1]},
                                              documents.SERIES).count('<c:dLblPos val="b"/>'), 2)

    def test_a_plan_of_the_reviewer_stays_short_and_never_needs_a_shell(self):
        verdict = lambda plan: json.dumps({'task_completed': False, 'should_continue': True, 'next_action_plan': plan},
                                          ensure_ascii=False)
        plan = lambda answer: json.loads(work.short_plan(answer))['next_action_plan']
        self.assertEqual(plan(verdict('run_bash powershell -Command "dir"')), work.NO_SHELL)
        self.assertLess(len(plan(verdict('写一段很长的报告。' * 300))), work.MOST_PLAN + 60)
        for same in (verdict('保存文件。'), verdict('recall_history last 5m' + ' ' * 600), 'done "x"', '', verdict(None)):
            self.assertEqual(work.short_plan(same), same)

    def test_the_next_request_knows_what_the_last_one_made(self):
        recent = [('excel', '工作簿1'), ('slides', r'C:\x\汇报.pptx')]
        got = work.advice('把地区对比那一页的标题改一下', recent=recent)
        self.assertIn(work.SLIDES, got)
        self.assertIn('PowerPoint "C:\\x\\汇报.pptx"', got)
        self.assertNotIn(work.SLIDES, work.advice('打开微信', recent=recent))
        tool = work.Work()
        tool.word.file, tool.used = r'C:\x\报告.docx', ['excel', 'word']
        self.assertEqual(tool.recent(), [('word', r'C:\x\报告.docx')])

    def test_own_files_are_written_again_and_changed_ones_are_kept(self):
        with tempfile.TemporaryDirectory() as folder:
            binned, path = [], Path(folder) / '报告.pdf'

            def to_bin(paths):
                binned.extend(p.read_text() for p in paths)
                for p in paths:
                    p.unlink()
            out = excel.Outputs(to_bin)
            path.write_text('of the user')
            self.assertEqual(out.goal(path).name, '报告 (2).pdf')
            path.write_text('one')
            out.note(path)
            self.assertEqual((out.goal(path), binned), (path, ['one']))
            path.write_text('two')
            out.note(path)
            path.write_text('changed by the user')
            self.assertEqual((out.goal(path).name, binned), ('报告 (2).pdf', ['one']))
            self.assertIn(path, out.known)


class ServiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_an_answer_that_hangs_is_asked_for_again(self):
        calls = []

        class Inner:
            last_usage = None

            async def stream_fast_action(self, messages):
                calls.append(1)
                if len(calls) == 1:
                    await asyncio.sleep(30)
                yield 'done "x"\n'
        with patch.object(voice, 'FIRST_WORD_S', .05), patch.object(voice, 'RETRY_WAITS_S', (0, 0, 0)):
            got = [part async for part in voice.Metered(Inner()).stream_fast_action([])]
        self.assertEqual((''.join(got).strip(), len(calls)), ('done "x"', 2))

    async def test_the_start_waits_for_a_slow_service_but_not_for_a_wrong_model(self):
        for kind, tries in (('bridge', len(voice.BRIDGE_START_S)), ('route', 1)):
            seen = []

            async def check(http, cfg=None, limit=None):
                seen.append(limit)
                raise voice.Unavailable(kind)
            with patch.object(voice, 'check_bridge', check), self.assertRaises(voice.Unavailable):
                await voice.reach_bridge(None)
            self.assertEqual(len(seen), tries)


class LineTests(unittest.TestCase):
    def through(self, text, size=0):
        lines, out = work.Lines(), ''
        for part in [text] if not size else [line for line in text.splitlines(keepends=True)]:
            out += lines.feed(part)
        return out + lines.end()

    def test_json_over_several_lines_and_with_curly_quotes_arrives_whole(self):
        from skydive_agent.actions.parser import parse_action_line
        text = 'say "好"\n{"verb":"word","op":"new",\n  "text":"他说“你好”,\n第二行 }"\n}\nclick 1 2 "x"\n'
        for size in (0, 1):
            got = self.through(text, size).splitlines()
            self.assertEqual((got[0], got[2], len(got)), ('say "好"', 'click 1 2 "x"', 3))
            command = parse_action_line(got[1])
            self.assertEqual((command.verb, command.args['text']), ('word', '他说“你好”,\n第二行 }'))

    def test_two_steps_on_one_line_are_two_steps(self):
        lines = work.Lines()
        got = lines.feed('{"verb":"grab","what":"table"}{"verb":"open_url","url":"https://a.b/?p={2}"}\n')
        self.assertEqual([json.loads(l)['verb'] for l in got.splitlines()], ['grab', 'open_url'])
        lines = work.Lines()
        self.assertIn('broken_line', lines.feed('{"verb":"grab"}{"verb":"open\n') + lines.end())

    def test_a_call_of_a_foreign_tool_is_answered_with_the_way_that_exists(self):
        lines = work.Lines()
        got = lines.feed('<｜｜DSML｜｜ calls>\n<｜｜DSML｜｜invoke name="run_bash">\ndel x\n') + lines.end()
        self.assertEqual(got, '{"verb":"run_bash"}\n')

    def test_files_of_an_earlier_request_are_told_to_the_next(self):
        text = work.advice('照片的名字还是改回原来的吧', recent=[('files', '1: Copied 3 files'), ('excel', 'C:\\a.xlsx')])
        self.assertIn('1: Copied 3 files', text)
        self.assertIn('was not done', text)
        self.assertNotIn('Steps with files', work.advice('照片改名', recent=[('excel', 'C:\\a.xlsx')]))

    def test_an_invented_request_ends_the_answer(self):
        lines = work.Lines()
        got = (lines.feed('{"verb":"look"}\n\nuser[MODE: FAST_ACTION]\nclick 1 1 "删除"\n') + lines.feed('done "x"\n')
               + lines.end())
        self.assertEqual((got.strip(), lines.over), ('{"verb": "look"}', True))

    def test_a_broken_line_is_told_and_does_not_swallow_the_next(self):
        got = self.through('{"verb":"excel","op":"write","rows":[[1,2]\n{"verb":"excel","op":"look"}\n').splitlines()
        self.assertEqual([json.loads(line)['verb'] for line in got], ['broken_line', 'excel'])
        self.assertEqual(json.loads(self.through('{"verb":"excel","op":"loo'))['verb'], 'broken_line')
        self.assertEqual(json.loads(self.through('{"verb":"excel","op":"look",}\n'))['op'], 'look')
        self.assertEqual(json.loads(self.through('{“verb”:“excel”,“op”:“look”}\n'))['op'], 'look')

    def test_the_right_manual_comes_with_the_request(self):
        for text, kind in (('帮我把这张表按地区汇总，再画个图表', 'excel'), ('做一个关于新产品的ppt', 'slides'), ('把下载文件夹整理一下', 'files'),
                           ('写一份工作总结文档', 'word'), ('把网页上的列表都抓下来', 'grab')):
            self.assertIn(kind, work.subjects(text), text)
            self.assertIn(work.MANUALS[kind], work.advice(text))
        self.assertEqual(work.advice('打开微信'), work.CORE)
        self.assertIn(work.EXCEL, work.advice('把它排个序', 'XLMAIN'))
        self.assertIn(work.WORD, work.manual('docx'))

    def test_every_step_in_the_manual_exists_and_has_words_for_the_user(self):
        tool = work.Work()
        for verb in ('excel', 'word', 'slides', 'files'):
            there = {name[3:] for name in dir(getattr(tool, verb)) if name.startswith('op_')}
            self.assertEqual(there - set(work._DOING[verb]), set(), verb)
            for name in there:
                self.assertRegex(work.MANUALS[verb], rf'\b{name}\b', verb)
        self.assertEqual(phrases.doing('excel', {'op': 'chart', 'title': '月度走势'}), '画图表「月度走势」')
        self.assertEqual(phrases.doing('excel', {'steps': [{'op': 'clean'}, {'op': 'chart'}]}), '清洗数据、画图表')


class Tool:
    """Stands in for Excel and the others."""
    def __init__(self, act): self.act = act
    def do(self, args): return self.act(args)


class TaskTests(_Long):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.goal, self.page, self.session._engine = 1, 1, self.engine
        self.did = []
        self.tool = self.session.work = work.Work(self.screen, home=own_home.HOME)

        def act(args):
            self.did.append(args)
            if args.get('op') == 'bad':
                raise OfficeError('No sheet is called "x"')
            if args.get('op') == 'delete':
                self.tool.permit('delete', '删除 3 行')
            if args.get('op') == 'slow':
                for _ in range(100):
                    com.check()
                    time.sleep(.05)
            return f'answer {len(self.did)}'
        self.tool.excel = self.tool.files = Tool(act)
        self.addCleanup(setattr, com, 'STOP', None)

    async def do(self, *replies, words='把表格分析一下'):
        self.replies = list(replies)
        return await asyncio.wait_for(self.session.perform(self.engine, words, source='text'), 20)

    @staticmethod
    def pictures(messages):
        return [sum(part.get('type') == 'image_url' for part in m['content']) if isinstance(m.get('content'), list)
                else 0 for m in messages]

    async def test_a_data_task_runs_without_pictures_and_without_the_mouse(self):
        result = await self.do('{"verb":"excel","op":"look"}\n',
                               '{"verb":"excel","steps":[{"op":"clean"},{"op":"chart","title":"“走势”"}]}\n',
                               'done "完成"\n')
        self.assertEqual(result['status'], 'completed')
        self.assertEqual([a['op'] for a in self.did], ['look', 'clean', 'chart'])
        self.assertEqual(self.did[2]['title'], '“走势”')
        self.deliver.assert_not_called()
        self.assertEqual([self.pictures(m)[-1] for m in self.asked], [1, 0, 0], 'only the first request has a picture')
        self.assertEqual(sum(self.pictures(self.asked[2])), 1, 'and the history does not bring one back')
        self.assertIn('# result: answer 1', self.last(self.asked[1]))
        self.assertIn('2: answer 3', self.last(self.asked[2]))

    async def test_look_brings_the_picture_back_and_blind_clicks_are_refused(self):
        await self.do('{"verb":"excel","op":"look"}\n', 'click 100 100 "确定"\n', '{"verb":"look"}\n', 'done "ok"\n')
        self.assertEqual([self.pictures(m)[-1] for m in self.asked[:4]], [1, 0, 1, 1])
        self.assertIn('no screenshot in this turn', self.last(self.asked[2]))
        self.deliver.assert_not_called()

    async def test_a_command_line_is_refused_with_the_way_that_exists(self):
        await self.do('{"verb":"run_bash","command":"dir"}\n', 'done "ok"\n')
        self.assertIn('There is no shell', self.last(self.asked[1]))
        self.assertNotIn('Not pressed', self.last(self.asked[1]))
        self.deliver.assert_not_called()

    async def test_a_failed_step_stops_the_turn_and_tells_what_is_done(self):
        await self.do('{"verb":"excel","steps":[{"op":"look"},{"op":"bad"},{"op":"chart"}]}\n{"verb":"excel","op":"save"}\n', 'done "x"\n')
        self.assertEqual([a['op'] for a in self.did], ['look', 'bad'])
        said = self.last(self.asked[1])
        self.assertIn('Step 2 of 3', said)
        self.assertIn('Steps 1-1 are done', said)

    async def test_a_risky_step_waits_for_the_user_and_no_means_no(self):
        for answer in (True, False):
            with self.subTest(answer=answer):
                self.asked.clear()
                self.did.clear()
                self.session.settings = Settings(confirm=True, yieldToUser=False)

                async def reply():
                    while not self.session.prompt:
                        await asyncio.sleep(.01)
                    self.assertEqual(self.session.prompt['reason'], 'delete')
                    self.session._resolve(answer)
                other = asyncio.create_task(reply())
                try:
                    result = await self.do('{"verb":"excel","op":"delete"}\n', 'done "ok"\n')
                except asyncio.CancelledError:
                    result = {'status': 'stopped'}
                await other
                self.assertEqual(result['status'] == 'completed', answer)
                self.assertEqual(bool(self.session.declined), not answer)

    async def test_stop_ends_a_long_step(self):
        self.replies = ['{"verb":"excel","op":"slow"}\n', '{"verb":"excel","op":"after"}\n']
        task = asyncio.create_task(self.session.perform(self.engine, '分析', source='text'))
        while not self.did:
            await asyncio.sleep(.01)
        began = time.monotonic()
        self.session.working.clear()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await self.engine.stop() if hasattr(self.engine, 'stop') else None
        for _ in range(100):
            if com.STOP and com.STOP():
                break
            await asyncio.sleep(.02)
        self.assertTrue(com.STOP(), 'the step was not told to stop')
        self.assertEqual(com.WORKER.run(lambda: 'free', 3), 'free')
        self.assertLess(time.monotonic() - began, 3)
        self.assertEqual([a['op'] for a in self.did], ['slow'])

    async def test_a_line_that_was_cut_off_is_sent_again(self):
        await self.do('{"verb":"excel","op":"write","rows":[[1,2', '{"verb":"excel","op":"write","rows":[[1,2]]}\n',
                      'done "x"\n')
        self.assertIn('cut off', self.last(self.asked[1]))
        self.assertEqual(len(self.did), 1)


for name in [n for n in dir(_Long) if n.startswith('test_')]:
    setattr(TaskTests, name, None)  # they have run in their own module
del _Long



class FittingStepTest(unittest.TestCase):
    """The real model wrote its own queries for an account that `reconcile` compares; its answer was wrong."""

    def test_the_step_for_the_request_is_named(self):
        for request, step in (('帮我对一下账，看看哪些对不上', 'reconcile'), ('把“发票”文件夹里的发票整理成一张表', 'invoices'), ('各部门预算和实际对比，谁超支了', 'budget'),
                              ('3月销售额为什么下降', 'reasons'), ('预测下三个月的销售额', 'forecast'), ('看看有没有可疑的报销', 'anomalies'), ('两边客户名称写法不一样，帮我配上', 'match')):
            self.assertEqual([name for name, _ in work.fitting(request)], [step], request)
            self.assertIn(f'"op":"{step}"', work.advice(request)[-600:])
        for request in ('按地区汇总销售额', '把账号列设成文本', '把对账单上的抬头改成红色', '做一份3月销售月报', '给发票号这一列排序'):
            self.assertEqual(work.fitting(request), [], request)
        self.assertNotIn('step of its own', work.advice('为什么网速下降了'))

    def test_a_query_in_its_place_is_told_once(self):
        tool = work.Work(None, home=Path(tempfile.mkdtemp()))
        tool.words = lambda: '帮我对一下账'
        tool.flow = Mock()
        tool.excel = Mock(**{'do.return_value': '12 rows'})
        self.assertNotIn('STOP', tool._one('excel', {'op': 'look'}))
        first = tool._one('excel', {'op': 'query', 'sql': 'SELECT 1'})
        self.assertIn('"op":"reconcile"', first)
        self.assertTrue(first.endswith('12 rows'))
        self.assertEqual(tool._one('excel', {'op': 'query', 'sql': 'SELECT 1'}), '12 rows')
        tool.words = lambda: '再对一下账'
        tool._one('excel', {'op': 'reconcile', 'with': '账簿'})
        self.assertEqual(tool._one('excel', {'op': 'query', 'sql': 'SELECT 1'}), '12 rows')


if __name__ == '__main__':
    unittest.main()
