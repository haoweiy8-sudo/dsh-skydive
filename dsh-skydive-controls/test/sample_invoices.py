"""Invoices that are made up, for the tests. Every name, number and amount in them is invented."""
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
