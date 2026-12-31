"""Japanese pages: kana put right, Japanese invoices, and the lost decimal point of Chinese ones."""
import own_home  # noqa: F401  (first: keeps the settings of the user out of the tests)
import tempfile
import unittest
from datetime import date
from pathlib import Path

import billing
import japanese_bills
import kana
import scanning
import sample_invoices


def page_of(*rows):
    return scanning.Page([[scanning.Cell(t, 300 * c, 40 * r, 300 * c + 20 * len(t), 40 * r + 20) for c, t in enumerate(row)] for r, row in enumerate(rows)])


def signs(text, x=0, y=0, size=20):
    return [(x + size * n, y, size * .9, size, c) for n, c in enumerate(text)]


class KanaTests(unittest.TestCase):
    def said(self, text, **how):
        return ''.join(kana._neighbours(signs(text, **how)))

    def test_signs_that_look_like_chinese_ones(self):
        for given, wanted in (('ニュ一ス', 'ニュース'), ('二ュース', 'ニュース'), ('夕クシー', 'タクシー'), ('口ボット', 'ロボット'), ('工レベーター', 'エレベーター'), ('ホテ卜', 'ホテト'), ('サ一バ一室', 'サーバー室')):
            self.assertEqual(self.said(given), wanted)

    def test_real_chinese_signs_stay(self):
        for text in ('一月と二月', '入口', '工業', '二ページ', '三セット', '夕食', '株式会社山口', '力を入れる', 'アイテム一覧', 'サービス一式', 'メニュー一覧'):
            self.assertEqual(self.said(text), text)
        self.assertEqual(self.said('エ業'), '工業')
        self.assertEqual(self.said('1ー2'), '1-2')

    def test_the_two_alphabets_do_not_mix(self):
        self.assertEqual(self.said('ベッド'), 'ベッド')
        self.assertEqual(self.said('べッド'), 'ベッド')
        self.assertEqual(self.said('食ベる'), '食べる')

    def test_a_cut_sign_and_a_ring_of_its_own(self):
        self.assertEqual([w[4] for w in kana.together([(0, 0, 8, 20, 'ノ'), (9, 0, 10, 20, 'レ'), (22, 0, 20, 20, 'ト')])], ['ル', 'ト'])
        self.assertEqual([w[4] for w in kana.together([(0, 0, 18, 20, 'ヒ'), (15, 0, 5, 5, '。')])], ['ヒ'])
        self.assertEqual([w[4] for w in kana.together([(0, 0, 18, 20, 'た'), (20, 15, 5, 5, '。')])], ['た', '。'])

    def test_drawn_signs_are_put_right_by_their_shape(self):
        from PIL import Image, ImageDraw, ImageFont
        text, wrong = 'ボールペンをちょうだい', 'ポールベンをちようだい'
        page = Image.new('L', (900, 100), 255)
        font = ImageFont.truetype('C:/Windows/Fonts/msgothic.ttc', 40)
        ImageDraw.Draw(page).text((20, 30), text, font=font, fill=0)
        words = [(20 + 40 * n, 30, 40, 40, c) for n, c in enumerate(wrong)]
        self.assertGreater(kana.belief([(*w[:4], c) for w, c in zip(words, text)], page), .85)
        self.assertEqual(''.join(w[4] for w in kana.settle(words, page)), text)

    def test_two_columns_at_other_heights_keep_their_signs(self):
        words = [*signs('お知らせします。', y=0), *signs('システムズ', x=400, y=9)]
        self.assertEqual(sorted(w[4] for w in kana.runs(words)), ['お知らせします。', 'システムズ'])
        words = [*signs('発行日'), (60, 0, 10, 20, '8', False, False), *signs('月', x=71)]
        self.assertEqual([c.text for c in scanning.layout(kana.runs(words))[0]], ['発行日8月'])


class JapaneseBillTests(unittest.TestCase):
    def paper(self, **new):
        cells = dict(total='¥110,000', net='¥100,000', tax='¥10,000', number='請求番号：INV-20260001', day='発行日：令和8年4月5日', reg='登録番号：T8040001999013')
        cells.update(new)
        return page_of(['請求書'], ['株式会社サンプル工業 御中', cells['number']], [cells['day'], '株式会社さくら商事'], [cells['reg'], '東京都見本町1-2-3'],
                       ['ご請求金額', cells['total']], ['品名', '数量', '金額'], ['紙', '10', '100,000'], ['小計', cells['net']], ['消費税(10%)', cells['tax']], ['合計', cells['total']],
                       ['お支払期限：2026年5月31日'])

    def test_everything_is_read_and_checked(self):
        got = billing.understand(self.paper())
        self.assertEqual((got.state, got.why), (billing.CHECKED, []))
        self.assertEqual((got.number, got.day, got.seller, got.buyer, got.kind, got.currency), ('INV-20260001', date(2026, 4, 5), '株式会社さくら商事', '株式会社サンプル工業', '請求書', 'JPY'))
        self.assertEqual((got.net, got.tax, got.total, got.rate, got.registration), (10000000, 1000000, 11000000, 10, 'T8040001999013'))

    def test_what_does_not_fit_is_told(self):
        self.assertIn('不等于合计', ' '.join(billing.understand(self.paper(net='¥100,900')).why))
        self.assertEqual(billing.understand(self.paper(day='発行日：看不清')).state, billing.LOOK)
        self.assertEqual(billing.understand(self.paper(number='x')).state, billing.LOOK)
        self.assertEqual(billing.understand(self.paper(reg='登録番号：T80400')).state, billing.LOOK)
        self.assertEqual(billing.understand(page_of(['領収書'], ['株式会社A 御中', '発行日：2026年4月5日'], ['株式会社B商店'], ['合計', '¥1,000'])).state, billing.LOOK)

    def test_two_rates_and_a_receipt_with_the_tax_inside(self):
        page = page_of(['領収書'], ['株式会社A工業 御中', '2026年4月5日'], ['株式会社B商店', 'No.12345'], ['領収金額', '¥3,260'], ['8%対象 2,000円 消費税 160円'], ['10%対象 1,000円 消費税 100円'], ['小計', '¥3,000'], ['合計', '¥3,260'])
        got = billing.understand(page)
        self.assertEqual((got.net, got.tax, got.total, got.state), (300000, 26000, 326000, billing.CHECKED))
        page = page_of(['領収書'], ['株式会社A工業 御中', '2026年4月5日'], ['株式会社B商店', 'No.12345'], ['合計', '¥1,100'], ['内消費税', '¥100'])
        got = billing.understand(page)
        self.assertEqual((got.net, got.tax, got.total, got.state), (100000, 10000, 110000, billing.CHECKED))

    def test_a_chinese_invoice_is_not_taken_for_a_japanese_one(self):
        self.assertFalse(japanese_bills.fits('电子发票（普通发票）价税合计 銀行'))
        self.assertTrue(japanese_bills.valid_registration('T8040001999013'))
        self.assertFalse(japanese_bills.valid_registration('T8040001999014'))


class PointTests(unittest.TestCase):
    def rows(self, net, tax):
        return page_of(['合', '计', net, tax]).rows

    def test_a_lost_point_comes_back_only_when_the_sum_proves_it(self):
        self.assertEqual(billing._pointless(self.rows('¥1090.60', '¥14178'), 123238, None), (109060, 14178))
        self.assertEqual(billing._pointless(self.rows('¥1960178', '¥254823'), None, 2215001), (1960178, 254823))
        self.assertIsNone(billing._pointless(self.rows('¥1090.60', '¥14179'), 123238, None))
        self.assertIsNone(billing._pointless(self.rows('¥1090.60', '¥14178'), None, None))


class CodeTests(unittest.TestCase):
    def test_letters_before_a_number_are_kept_and_compared(self):
        word = lambda t: [(0, 0, 12 * len(t), 20, t)]
        got = scanning.fuse(word('INV-20260001'), word('INV-20260001'), word('IN-20260001'), word('INV-20260001'))
        self.assertEqual([g[4] for g in got], ['INV-20260001'])
        self.assertEqual(scanning._figures(word('T8040001999013'))[0][4], 'T8040001999013')
        self.assertEqual(scanning._figures(word('Y12345678'))[0][4], '¥12345678')

    def test_kana_are_not_read_as_figures(self):
        got = scanning.fuse(signs('アップデート'), signs('アップデート'), [(20, 0, 60, 20, '703')], [(20, 0, 60, 20, '703')])
        self.assertEqual(''.join(g[4] for g in got), 'アップデート')


class LiveJapaneseTests(unittest.TestCase):
    """With the recognition of Windows; needs the Japanese language of Windows."""

    def test_japanese_invoices_from_pictures(self):
        with tempfile.TemporaryDirectory() as folder:
            facts = {}
            for n, look in enumerate(({}, dict(tilt=1.0, noise=25))):
                one = sample_invoices.japanese(4 * n, 5)
                path = Path(folder) / f'{n}.png'
                sample_invoices.draw_japanese(one, **look).save(path)
                facts[path] = one
            got = scanning.read(list(facts))
        for path, one in facts.items():
            page = got[path][0]
            if not kana.KANA.search('\n'.join(page.lines())):
                self.skipTest('Windows has no Japanese recognition here')
            bill = billing.understand(page)
            self.assertEqual((bill.total, bill.net, bill.tax, bill.buyer, bill.day), (one['total'] * 100, one['net'] * 100, one['tax'] * 100, one['buyer'], one['date']))


if __name__ == '__main__':
    unittest.main()
