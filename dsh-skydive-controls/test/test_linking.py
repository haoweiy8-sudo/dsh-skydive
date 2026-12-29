"""Typed figures that belong to a sheet. Without Office."""
import unittest

import documents
import flows
import linking

OLD = {'地区汇总': {'count': 4, 'names': ['地区', '销售额合计', '成本合计'], 'rows': [['东区', 176399.0, 2023.0], ['西区', 147651.0, 1881.0], ['南区', 143428.0, 1911.0], ['北区', 89219.0, 1955.0]],
                'total': ['合计', 556697.0, 7770.0]}, '明细': {'count': 120}}
NEW = {'地区汇总': {'count': 4, 'names': ['地区', '销售额合计', '成本合计'], 'rows': [['北区', 170459.0, 2557.0], ['西区', 159144.5, 2051.0], ['南区', 107454.0, 1491.0], ['东区', 107105.0, 1716.0]],
                'total': ['合计', 544162.5, 7815.0]}, '明细': {'count': 131}}
TABLE = [['地区', '销售额合计（元）', '成本合计（元）'], ['东区', '176,399', '2,023'], ['西区', '147,651', '1,881'], ['南区', '143,428', '1,911'], ['北区', '89,219', '1,955'], ['合计', '556,697', '7,770']]


class LinkTests(unittest.TestCase):
    def test_a_typed_table_is_the_sheet(self):
        self.assertEqual(linking.table_like(TABLE, OLD), {'sheet': '地区汇总', 'columns': ['地区', '销售额合计', '成本合计'], 'header': TABLE[0], 'total': True})
        self.assertEqual(linking.table_like(TABLE[:3], OLD)['top'], 2)
        self.assertEqual(linking.table_like([['区', '万元'], ['东区', '17.64万'], ['西区', 14.7651e4]], OLD)['columns'], ['地区', '销售额合计'])

    def test_one_other_figure_and_it_is_not(self):
        for row, col, value in ((1, 1, '176,398'), (5, 2, '7,771'), (2, 0, '西南')):
            wrong = [list(r) for r in TABLE]
            wrong[row][col] = value
            self.assertIsNone(linking.table_like(wrong, OLD), value)
        self.assertIsNone(linking.table_like([TABLE[0], TABLE[2], TABLE[1]], OLD))
        self.assertIsNone(linking.table_like([['地区', '备注'], ['东区', '好'], ['西区', '好']], OLD))

    def test_a_text_is_cut_only_at_linked_tables(self):
        text = '## 一\n\n| 地区 | 额 |\n| --- | ---: |\n| 东区 | 1 |\n\n尾'
        self.assertEqual(linking._pieces(text, lambda rows: None), [text])
        self.assertEqual(linking._pieces(text, lambda rows: {'sheet': 'x'}), ['## 一\n', {'table': {'sheet': 'x'}}, '\n尾'])

    def test_text_and_blocks_are_both_written(self):
        given = documents.given_blocks
        self.assertEqual(given({'text': 'A', 'blocks': ['text', {'chart': 'c'}, 'text', '## B']}), ['A', {'chart': 'c'}, '## B'])
        self.assertEqual(given({'text': 'A', 'blocks': [{'chart': 'c'}]}), ['A', {'chart': 'c'}])
        self.assertEqual(given({'text': 'A', 'blocks': ['A', 'B']}), ['A', 'B'])
        self.assertEqual((given({'content': ['x', 'y']}), given({'blocks': 'x'}), given({'text': 'x'}), given({})), (['x', 'y'], ['x'], ['x'], []))


class FreshTests(unittest.TestCase):
    def line(self, text, key='text', same=False):
        self.fresh = linking.Fresh(OLD, NEW, {}, flows._PERIOD, same)
        return self.fresh._line(text, key)

    def test_figures_of_one_cell_are_new(self):
        for old, new in (('本月共 120 笔，涉及东区、西区、南区、北区，销售额合计 556,697 元。', '本月共 131 笔，涉及东区、西区、南区、北区，销售额合计 544,162.50 元。'),
                         ('- 东区销售 176,399 元，西区成本 1,881 元。', '- 东区销售 107,105 元，西区成本 2,051 元。'), ('全月销售额 55.67 万元。', '全月销售额 54.42 万元。')):
            self.assertEqual(self.line(old), new)
            self.assertEqual(self.fresh.left, [])

    def test_the_rest_is_marked(self):
        for text in ('最高的是东区（176,399 元）。', '东区领先，北区需重点关注。', '毛利率 35%。', '北区 176,399 元。', '整体增长明显。', '共 119 笔。', '每单 75 元。', '东区排第一位。'):
            self.assertEqual(self.line(text), linking.MARK + text)
            self.assertEqual(len(self.fresh.left), 1)
        self.assertEqual(self.line('东区 176,399 元。东区最高。'), '东区 107,105 元。' + linking.MARK + '东区最高。')

    def test_what_has_no_figure_stays(self):
        for text in ('## 一、按地区汇总', '第一部分 概况', '4月销售月报', '各区情况见下表。', '1. 建议下月继续跟进', '第 2 页', ''):
            self.assertEqual(self.line(text), text)
        self.assertEqual(self.line('销售额增长情况', 'title'), '销售额增长情况')

    def test_an_area_that_is_gone_is_marked(self):
        new = {'地区汇总': {**NEW['地区汇总'], 'rows': NEW['地区汇总']['rows'][:3]}}
        fresh = linking.Fresh(OLD, new, {}, flows._PERIOD)
        self.assertEqual(fresh._line('覆盖东区、西区。', 'text'), linking.MARK + '覆盖东区、西区。')

    def test_the_same_data_changes_nothing(self):
        for text in ('最高的是东区（176,399 元）。', '毛利率 35%。'):
            self.assertEqual(self.line(text, same=True), text)

    def test_blocks_and_slides(self):
        fresh = linking.Fresh({}, {}, {}, flows._PERIOD)
        got = fresh.step({'op': 'new', 'path': '桌面\\4月 12.docx', 'title': '4月报', 'blocks': [{'table': [['a', 'b'], ['x', 5]]}, {'table': {'sheet': '汇总', 'top': 5}}, {'chart': '3 区'}]})
        self.assertEqual(got['blocks'], [{'table': [['a', 'b'], ['x', 5]], 'caption': linking.MARK + '这里是上次手工写的数字'}, {'table': {'sheet': '汇总', 'top': 5}}, {'chart': '3 区'}])
        self.assertEqual((got['path'], got['title']), ('桌面\\4月 12.docx', '4月报'))
        got = fresh.step({'op': 'new', 'slides': [{'title': '占比', 'chart': {'kind': 'pie', 'x': ['a'], 'y': {'额': [5]}}}, {'title': '结论', 'bullets': ['共 35 家']}]})
        self.assertEqual([s['title'] for s in got['slides']], [linking.MARK + '占比', '结论'])
        self.assertEqual(got['slides'][1]['bullets'], [linking.MARK + '共 35 家'])

    def test_what_is_looked_for_is_not_changed(self):
        fresh = linking.Fresh(OLD, NEW, {}, flows._PERIOD)
        self.assertEqual(fresh.step({'op': 'replace', 'find': '共 35 家', 'new': '共 36 家'}), {'op': 'replace', 'find': '共 35 家', 'new': linking.MARK + '共 36 家'})


if __name__ == '__main__':
    unittest.main()
