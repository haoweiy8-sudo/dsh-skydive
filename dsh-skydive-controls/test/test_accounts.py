"""Names that mean the same, accounts, forecasts, plans and odd rows: the calculations, without Office."""
import math
from pathlib import Path
import random
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import matching as m
import planning as p
import tables
from tables import DataError

E = m.Entry


def table(names, rows, dates=()):
    made = tables.Table(names, rows)
    return tables.describe(made, set(dates))


def states(left, right, **how):
    return [(g.state, g.left, g.right) for g in m.Reconciler(left, right, **how).run()]


class SentenceTests(unittest.TestCase):
    def test_changed_sentences_are_whole(self):
        from revising import changed_part as part
        for old, new, wanted in (('甲。应于 3 月 31 日前。罚 0.5%。', '甲。应于 4 月 15 日前。罚 0.5%。', ('应于 3 月 31 日前。', '应于 4 月 15 日前。')),
                                 ('一式两份。', '一式两份，各执一份。', ('一式两份。', '一式两份，各执一份。')), ('甲。乙。', '甲。', ('乙。', '')),
                                 ('甲。', '甲。新句。', ('', '新句。')), ('', '新段', ('', '新段')), ('同', '同', ('同', '同'))):
            self.assertEqual(part(old, new), wanted)

    def test_a_text_is_not_a_field(self):
        from documents import _WRITTEN
        self.assertTrue(all(map(_WRITTEN.search, ('| a | b |\n| --- | --- |\n| 1 | 2 |', '前言\n# 一'))))
        self.assertFalse(any(map(_WRITTEN.search, ('张三', '上海 | 北京', 'a\nb', '#1 号', '- 一\n- 二'))))


class NameTests(unittest.TestCase):
    def test_the_same_company_in_other_spellings(self):
        for a, b in (('华为技术有限公司', '华为技术'), ('上海 华为技术(中国)有限公司', '上海华为技术（中国）有限公司'), ('Apple Inc.', 'APPLE'), ('（株）山田', '山田株式会社')):
            self.assertGreaterEqual(m.alike(a, b)[0], m.SURE, (a, b))

    def test_only_likely_or_different_is_never_certain(self):
        for a, b in (('华东一厂', '华东二厂'), ('北京京东', '上海京东'), ('中石化', '中国石油化工股份有限公司'), ('阿里巴巴', '阿里巴巴（中国）有限公司'),
                     ('张三商贸有限公司', '张山商贸有限公司'), ('万科集团', '万科股份有限公司'), ('工商银行北京分行', '工商银行'), ('第3门店', '第4门店'), ('A101', 'A102'),
                     ('深圳市大疆创新科技有限公司', '大疆创新科技有限公司')):
            self.assertLess(m.alike(a, b)[0], m.SURE, (a, b))
        for a, b in (('中石化', '中国石油化工股份有限公司'), ('阿里巴巴', '阿里巴巴（中国）有限公司'), ('张三商贸有限公司', '张山商贸有限公司')):
            self.assertGreaterEqual(m.alike(a, b)[0], m.LIKELY, (a, b))

    def test_pairs_say_which_are_certain(self):
        found = {f[0]: (f[1], f[3]) for f in m.pairs(['华为技术', '小米', '海尔', '格力'], ['华为技术有限公司', '小米科技有限公司', '格力', '美的集团'])}
        self.assertEqual(found, {'华为技术': ('华为技术有限公司', '同一家'), '小米': ('小米科技有限公司', '请核对'), '海尔': ('', '没有找到'), '格力': ('格力', '相同')})

    def test_two_equal_partners_are_a_question(self):
        self.assertEqual(m.pairs(['宏达'], ['宏达有限公司', '宏达公司'])[0][3], '请核对')

    def test_families_in_one_column(self):
        found = m.families(['华为技术有限公司'] * 3 + ['华为技术', '小米', '小米', '小米科技', 'Xiaomi', 'xiaomi ', '海尔'])
        self.assertEqual({(frozenset(n for n, _ in members), verdict) for members, verdict, _ in found},
                         {(frozenset(('华为技术有限公司', '华为技术')), '同一家'), (frozenset(('小米', '小米科技')), '请核对'), (frozenset(('Xiaomi', 'xiaomi')), '同一家')})


class ReconcileTests(unittest.TestCase):
    def test_by_number_then_amount_then_several(self):
        left = [E(0, 10000, 100, '', 'A1'), E(1, 5000, 101, '', 'A2'), E(2, 77700, 105), E(3, 90000, 110), E(4, 1234, 120)]
        right = [E(0, 10000, 100, '', 'A1'), E(1, 5100, 101, '', 'A2'), E(2, 77700, 107), E(3, 30000, 110), E(4, 60000, 111)]
        self.assertEqual(states(left, right), [('一致', [0], [0]), ('金额不符', [1], [1]), ('一致', [2], [2]), ('一致', [3], [3, 4]), ('只在左边', [4], [])])

    def test_too_late_is_not_the_same(self):
        self.assertEqual([s for s, _, _ in states([E(0, 500, 100)], [E(0, 500, 104)])], ['只在左边', '只在右边'])
        self.assertEqual([s for s, _, _ in states([E(0, 500, 100)], [E(0, 500, 104)], days=5)], ['一致'])

    def test_what_fits_twice_is_a_question(self):
        self.assertEqual(sorted(s for s, _, _ in states([E(0, 500, 100), E(1, 500, 100)], [E(0, 500, 100)])), sorted(['请核对', '只在左边']))

    def test_another_name_is_a_question(self):
        self.assertEqual(states([E(0, 500, 100, '海尔集团')], [E(0, 500, 100, '格力电器')])[0][0], '请核对')

    def test_an_entry_steps_aside_for_one_more(self):
        got = states([E(0, 500, 100), E(1, 500, 103)], [E(0, 500, 102), E(1, 500, 106)], days=3)
        self.assertEqual(sorted(s for s, _, _ in got), ['一致', '一致'])

    def test_several_ways_to_split_are_a_question(self):
        got = states([E(0, 10000, 100)], [E(0, 4000, 100), E(1, 6000, 100), E(2, 3000, 100), E(3, 7000, 100)])
        self.assertEqual(got[0][0], '请核对')

    def test_a_reversal_on_one_side(self):
        self.assertIn(('请核对', [0, 1], []), states([E(0, 700, 100), E(1, -700, 105)], [E(0, 9, 100)]))

    def test_opposite_signs_are_noticed(self):
        a = [E(i, v, 1) for i, v in enumerate((100, -250, 330, 470))]
        self.assertTrue(m.opposite(a, [E(i, -e.cents, 1) for i, e in enumerate(a)]))
        self.assertFalse(m.opposite(a, a))

    def test_a_long_account_with_a_known_answer(self):
        r = random.Random(5)
        left, right, alone = [], [], 0
        for i in range(800):
            c, d = r.randrange(1000, 99999999), 46000 + r.randrange(300)
            left.append(E(i, c, d))
            k = r.random()
            if k < .8:
                right.append(E(len(right), c, d + r.randrange(4)))
            elif k < .9:
                a, b = sorted(r.sample(range(1, c), 2))
                for part in (a, b - a, c - b):
                    right.append(E(len(right), part, d + r.randrange(3)))
            else:
                alone += 1
        got = m.Reconciler(left, right).run()
        self.assertEqual(sorted(i for g in got for i in g.left), list(range(len(left))))
        self.assertEqual(sorted(i for g in got for i in g.right), list(range(len(right))))
        self.assertEqual((sum(g.state == '只在左边' for g in got), sum(g.state == '只在右边' for g in got)), (alone, 0))
        for g in got:
            if g.state == '一致':
                self.assertEqual(g.difference(left, right), 0)


class PlanningTests(unittest.TestCase):
    def test_a_season_and_a_trend_go_on(self):
        true = [100 + 3 * i + 20 * math.sin(i % 12 / 12 * 6.283) for i in range(42)]
        got = p.forecast(true[:36], 6, 12)
        for a, b in zip(got['values'], true[36:]):
            self.assertLess(abs(a / b - 1), .06)

    def test_a_flat_line_stays_flat(self):
        got = p.forecast([50] * 12, 3, 12)
        self.assertEqual([round(v, 6) for v in got['values']], [50] * 3)

    def test_the_limits_hold_what_they_say(self):
        hit = 0
        for s in range(150):
            q = random.Random(s)
            w = [100 + 2 * i + q.gauss(0, 8) for i in range(24)]
            got = p.forecast(w[:20], 4)
            hit += sum(a <= y <= b for a, b, y in zip(got['low'], got['high'], w[20:]))
        self.assertTrue(.75 <= hit / 600 <= .92, hit / 600)

    def test_too_little_is_refused(self):
        with self.assertRaises(DataError):
            p.forecast([1, 2, 3], 2)

    def test_more_cost_is_bad_and_more_income_is_good(self):
        self.assertEqual([p.judge(100, 130, True, .1), p.judge(100, 130, False, .1), p.judge(100, 70, True, .1), p.judge(100, 70, False, .1), p.judge(100, 105, True, .1),
                          p.judge(None, 5, True, .1), p.judge(5, None, True, .1)],
                         ['超支 30.0%', '超额 30.0%', '节约 30.0%', '未达成 30.0%', '正常', '没有预算', '没有发生'])

    def test_price_quantity_and_mix_add_up(self):
        r = random.Random(3)
        for _ in range(50):
            sides = [{k: (r.randrange(1, 90), r.uniform(5, 900)) for k in r.sample('abcdefgh', 6)} for _ in range(2)]
            parts, whole = p.price_and_volume(*sides)
            self.assertAlmostEqual(sum(parts.values()), whole, 6)
        parts, _ = p.price_and_volume({'a': (10, 100)}, {'a': (12, 144)})
        self.assertEqual([round(parts[k], 6) for k in ('数量变化', '价格变化')], [20, 24])

    def test_odd_rows(self):
        rows = [[f'P{i:03d}', 46000 + i, f'客户{i % 7}', 100 + i % 9] for i in range(1, 41)]
        del rows[20]  # P021
        rows.append(['P005', 46041, '客户1', 103])
        rows[9][3] = 9800
        rows[30][3] = -104
        rows += [['P042', 46041, '甲', 107.5], ['P043', 46041, '甲', 107.5]]
        found, _ = p.anomalies(table(['单号', '日期', '客户', '金额'], rows, {1}), ['金额'], None, '客户', '日期', '单号')
        kinds = {(r, kind) for r, kind, *_ in found}
        for wanted in ((9, '数值异常'), (30, '符号异常'), (39, '编号重复'), (41, '疑似重复'), (20, '编号断开')):
            self.assertIn(wanted, kinds)
        self.assertLessEqual(len(found), 8, found)

    def test_ordinary_rows_are_left_alone(self):
        r = random.Random(8)
        rows = [[1000 + i, 46000 + i // 4, f'客户{r.randrange(40)}', round(r.lognormvariate(6, .8), 2)] for i in range(600)]
        found, _ = p.anomalies(table(['单号', '日期', '客户', '金额'], rows, {1}), ['金额'], None, '客户', '日期', '单号')
        self.assertLessEqual(len(found), 6, found)


if __name__ == '__main__':
    unittest.main()
