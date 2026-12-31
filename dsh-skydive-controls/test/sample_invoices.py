"""Invoices that are made up, for the tests. Every name, number and amount in them is invented."""
from datetime import date
from pathlib import Path
import random

from PIL import Image, ImageDraw, ImageFilter, ImageFont

UP = '零壹贰叁肆伍陆柒捌玖'


def in_words(cents):
    """123456 -> 壹仟贰佰叁拾肆元伍角陆分"""
    yuan, out = cents // 100, ''
    for power, unit in ((10 ** 8, '亿'), (10 ** 4, '万'), (1, '')):
        part, yuan = divmod(yuan, power)
        if not part:
            continue
        text, gap = '', False
        for p, u in ((1000, '仟'), (100, '佰'), (10, '拾'), (1, '')):
            d, part = divmod(part, p)
            if d:
                text += ('零' if gap and (text or out) else '') + UP[d] + u
                gap = False
            else:
                gap = True
        out += text + unit
    out = (out or '零') + '元'
    jiao, fen = divmod(cents % 100, 10)
    return out + ('整' if not cents % 100 else (UP[jiao] + '角' if jiao else '零') + (UP[fen] + '分' if fen else '整'))


def invoice(n, seed=7, wrong=None):
    """The facts of invoice number n."""
    dice = random.Random(f'{seed}-{n}')
    rate = dice.choice((1, 3, 6, 9, 13))
    lines = []
    for _ in range(dice.choice((1, 2, 3))):
        count, price = dice.randint(1, 40), dice.randint(500, 90000)
        lines.append((dice.choice(('*办公用品*复印纸', '*运输服务*货物运输', '*信息技术服务*软件服务', '*餐饮服务*餐费', '*纸制品*包装箱')), count, price, count * price))
    net = sum(line[3] for line in lines)
    tax = round(net * rate / 100)
    return {'number': f'26{dice.randint(10 ** 17, 10 ** 18 - 1)}', 'date': f'2026年{dice.randint(1, 12):02}月{dice.randint(1, 28):02}日',
            'seller': dice.choice(('北京晨光文具有限公司', '上海瑞丰物流有限公司', '深圳云启科技有限公司', '成都味佳餐饮管理有限公司')), 'buyer': '杭州东方商贸有限公司',
            'rate': rate, 'lines': lines, 'net': net, 'tax': tax, 'total': net + tax + (wrong or 0), 'words': net + tax}


def draw(facts, scale=1.0, blur=0.0, tilt=0.0, noise=0):
    font = lambda size: ImageFont.truetype(r'C:\Windows\Fonts\simsun.ttc', size)
    page = Image.new('L', (1700, 1050), 255)
    pen = ImageDraw.Draw(page)

    def put(x, y, text, size=26):
        pen.text((x, y), text, font=font(size), fill=20)
    money = lambda c: f'{c / 100:.2f}'
    put(620, 40, '电子发票（普通发票）', 44)
    put(1180, 60, f'发票号码：{facts["number"]}')
    put(1180, 105, f'开票日期：{facts["date"]}')
    pen.rectangle((60, 160, 1640, 960), outline=60, width=2)
    pen.line((60, 300, 1640, 300), fill=60, width=2)
    pen.line((850, 160, 850, 300), fill=60, width=2)
    put(80, 180, f'购买方名称：{facts["buyer"]}')
    put(80, 240, '统一社会信用代码：91330100MA0000001X')
    put(870, 180, f'销售方名称：{facts["seller"]}')
    put(870, 240, '统一社会信用代码：91110100MA0000002Y')
    spots = (80, 620, 800, 1010, 1260, 1450)
    for x, name in zip(spots, ('项目名称', '数量', '单价', '金额', '税率', '税额')):
        put(x, 320, name)
    y = 370
    for name, count, price, amount in facts['lines']:
        for x, text in zip(spots, (name, str(count), money(price), money(amount), f'{facts["rate"]}%', money(round(amount * facts['rate'] / 100)))):
            put(x, y, text)
        y += 46
    pen.line((60, 780, 1640, 780), fill=60, width=2)
    put(80, 730, '合  计')
    put(1000, 730, '¥' + money(facts['net']))
    put(1440, 730, '¥' + money(facts['tax']))
    put(80, 800, '价税合计（大写）')
    put(400, 800, in_words(facts['words']))
    put(1080, 800, '（小写）¥' + money(facts['total']))
    pen.line((60, 850, 1640, 850), fill=60, width=2)
    put(80, 880, '备注：测试票据，内容均为虚构')
    if tilt:
        page = page.rotate(tilt, expand=True, fillcolor=255, resample=Image.BICUBIC)
    if scale != 1:
        page = page.resize((round(page.width * scale), round(page.height * scale)), Image.LANCZOS)
    if blur:
        page = page.filter(ImageFilter.GaussianBlur(blur))
    if noise:
        grain = Image.effect_noise(page.size, noise)
        page = Image.blend(page, grain, .18)
    return page.convert('RGB')


def save_pdf(pages, path):
    """A PDF that holds only pictures, like a scan."""
    pages[0].save(Path(path), 'PDF', resolution=150, save_all=True, append_images=pages[1:])

JA_ITEMS = [('コピー用紙 A4', 10), ('ボールペン(黒)', 10), ('トナーカートリッジ', 10), ('お弁当', 8), ('ミネラルウォーター', 8), ('ノートパソコン', 10), ('会議室利用料', 10), ('緑茶ペットボトル', 8), ('システム保守サービス', 10), ('クリアファイル', 10)]
JA_SELLERS = ['株式会社さくら商事', '東京オフィスサプライ株式会社', '有限会社みどり食品', '株式会社ヤマトシステムズ', '合同会社はなまる企画']
JA_BUYER = '株式会社サンプル工業'


def registration(rng):
    """A made-up 登録番号 whose check digit is right."""
    rest = [rng.randrange(10) for _ in range(12)]
    first = 9 - sum(d * (1 if n % 2 == 0 else 2) for n, d in enumerate(reversed(rest))) % 9
    return 'T' + str(first) + ''.join(map(str, rest))


def japanese(n, seed=5, wrong=0):
    """The facts of a made-up Japanese invoice: 請求書 with one or two rates, or a 領収書. Amounts in yen."""
    rng = random.Random(seed * 1000 + n)
    kind = ('請求書', '請求書', '領収書', '納品書')[n % 4]
    two = n % 3 == 0
    lines = []
    for name, rate in rng.sample([i for i in JA_ITEMS if two or i[1] == 10], rng.randint(2, 4)):
        count, price = rng.randint(1, 30), rng.randint(8, 900) * 10
        lines.append((name, count, price, count * price, rate))
    by = {r: sum(a for *_, a, rate in lines if rate == r) for r in (10, 8) if any(rate == r for *_, rate in lines)}
    taxes = {r: a * r // 100 for r, a in by.items()}
    net, tax = sum(by.values()), sum(taxes.values())
    day = date(2026, rng.randint(1, 11), rng.randint(1, 28))
    return dict(kind=kind, number=f'{"INV" if n % 2 else "No"}-{day.year}{rng.randint(100, 9999):04}', date=day, era=n % 5 == 1, seller=rng.choice(JA_SELLERS), buyer=JA_BUYER,
                registration=registration(rng), lines=lines, by=by, taxes=taxes, net=net, tax=tax, total=net + tax + wrong)


def draw_japanese(facts, scale=1.0, blur=0.0, tilt=0.0, noise=0, font='YuGothM.ttc'):
    f = lambda size: ImageFont.truetype('C:/Windows/Fonts/' + font, size)
    sheet = Image.new('RGB', (1240, 1400), 'white')
    pen = ImageDraw.Draw(sheet)
    day = facts['date']
    pen.text((620, 60), '  '.join(facts['kind']), font=f(52), fill='black', anchor='mt')
    pen.text((90, 170), facts['buyer'] + ' 御中', font=f(34), fill='black')
    pen.text((760, 170), ('伝票番号：' if facts['kind'] == '納品書' else facts['kind'][:2] + '番号：') + facts['number'], font=f(24), fill='black')
    written = f'令和{day.year - 2018}年{day.month}月{day.day}日' if facts['era'] else f'{day.year}年{day.month}月{day.day}日'
    pen.text((760, 210), '発行日：' + written, font=f(24), fill='black')
    pen.text((760, 270), facts['seller'], font=f(28), fill='black')
    pen.text((760, 312), '登録番号：' + facts['registration'], font=f(22), fill='black')
    pen.text((760, 346), '東京都千代田区見本町1-2-3', font=f(22), fill='black')
    pen.text((90, 260), {'請求書': '下記のとおりご請求申し上げます。', '領収書': '上記正に領収いたしました。', '納品書': '下記のとおり納品いたします。'}[facts['kind']], font=f(24), fill='black')
    pen.text((90, 330), {'請求書': 'ご請求金額', '領収書': '領収金額', '納品書': '合計金額'}[facts['kind']] + f'  ¥{facts["total"]:,}', font=f(38), fill='black')
    top, edges = 430, (90, 560, 690, 860, 990, 1150)
    rows = [('品名', '数量', '単価', '税率', '金額')] + [(name + (' ※' if rate == 8 else ''), str(count), f'{price:,}', f'{rate}%', f'{amount:,}') for name, count, price, amount, rate in facts['lines']]
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            pen.text((edges[c] + 12, top + 12) if c == 0 else (edges[c + 1] - 12, top + 12), text, font=f(24), fill='black', anchor='lt' if c == 0 else 'rt')
        top += 50
    for n in range(len(rows) + 1):
        pen.line((edges[0], 430 + 50 * n - 6, edges[-1], 430 + 50 * n - 6), fill='black', width=2)
    for x in edges:
        pen.line((x, 424, x, top - 6), fill='black', width=2)
    top += 20
    for label, value in (('小計', facts['net']), ('消費税', facts['tax']), ('合計', facts['total'])):
        pen.text((870, top), label, font=f(26), fill='black')
        pen.text((1138, top), f'¥{value:,}', font=f(26), fill='black', anchor='rt')
        top += 46
    if len(facts['by']) > 1:
        for rate, amount in facts['by'].items():
            pen.text((90, top), f'{rate}%対象 {amount:,}円  消費税 {facts["taxes"][rate]:,}円', font=f(22), fill='black')
            top += 38
    if facts['kind'] == '請求書':
        pen.text((90, top + 30), 'お支払期限：2026年12月31日', font=f(22), fill='black')
        pen.text((90, top + 66), 'お振込先：みほん銀行 見本支店 普通 1234567', font=f(22), fill='black')
    sheet = sheet.crop((0, 0, 1240, min(1400, top + 140)))
    if tilt:
        sheet = sheet.rotate(tilt, expand=True, fillcolor='white', resample=Image.BICUBIC)
    if scale != 1:
        sheet = sheet.resize((round(sheet.width * scale), round(sheet.height * scale)), Image.LANCZOS)
    if blur:
        sheet = sheet.filter(ImageFilter.GaussianBlur(blur))
    if noise:
        sheet = Image.blend(sheet, Image.effect_noise(sheet.size, noise).convert('RGB'), .15)
    return sheet
