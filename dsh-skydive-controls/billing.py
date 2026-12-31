"""Invoices and pictures of tables as sheets. A part of the class Excel in excel.py.

An invoice says the same thing several times: in digits, in words, as net and tax, and line by line. These are held against
each other, so that a misread digit shows. A figure is never repaired in silence: what does not fit is marked for the user.
"""
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
import re
import time
import unicodedata

from com import OfficeError
import japanese_bills
import scanning
import tables
from tables import truthy

_DIGIT = {c: n for n, group in enumerate(('零〇', '壹一弌', '贰二貳贮', '叁三叄参', '肆四', '伍五', '陆六陸', '柒七', '捌八', '玖九')) for c in group}
_UNIT = {'拾': 10, '十': 10, '佰': 100, '百': 100, '仟': 1000, '千': 1000}
_WORDS = re.compile(rf'[{"".join(_DIGIT)}{"".join(_UNIT)}万萬亿億圆元圓角分整正]{{3,}}')
_MONEY = re.compile(r'(?<![\d.])-?\d{1,3}(?:,\d{3})+\.\d{2}(?!\d)|(?<![\d.,])-?\d+\.\d{2}(?!\d)')
RATES = (0, 1, 1.5, 3, 5, 6, 9, 10, 11, 13, 16, 17)
CHECKED, LOOK, TWICE, UNKNOWN = '已核对', '请核对', '重复', '没认出'
PATIENCE = 840  # seconds for all files of one step
_YELLOW, _RED = 0xCCF2FF, 0xCEC7FF


def from_words(text):
    """Cents of an amount in words like 壹仟贰佰叁拾肆元伍角陆分, or None."""
    text = text.replace('萬', '万').replace('億', '亿').replace('圓', '元').replace('圆', '元')
    if '元' not in text and '角' not in text and '分' not in text:
        return None
    whole, _, rest = text.partition('元') if '元' in text else ('', '', text)
    total = part = digit = 0
    for c in whole:
        if c in _DIGIT:
            digit = _DIGIT[c]
        elif c in _UNIT:
            part += (digit or (1 if not part else 0)) * _UNIT[c]
            digit = 0
        elif c in '万亿':
            total = total + (part + digit) * 10 ** 4 if c == '万' else (total + part + digit) * 10 ** 8
            part = digit = 0
        else:
            return None
    cents = (total + part + digit) * 100
    for c, unit in re.findall(rf'([{"".join(_DIGIT)}])([角分])', rest):
        cents += _DIGIT[c] * (10 if unit == '角' else 1)
    return cents


def cents(text):
    return round(float(re.sub(r'[^\d.-]', '', text)) * 100)


@dataclass
class Invoice:
    file: str
    page: int = 1
    number: str = ''
    day: object = None
    seller: str = ''
    buyer: str = ''
    net: object = None  # cents
    tax: object = None
    total: object = None
    words: object = None
    rate: object = None
    state: str = LOOK
    why: list = field(default_factory=list)
    unsure: set = field(default_factory=set)  # names of the fields that are not certain
    currency: str = 'CNY'
    kind: str = ''  # 請求書, 領収書 ... of a Japanese one
    registration: str = ''  # 登録番号 of a Japanese one


def _name(text):
    text = re.sub(r'^[\s:：.。．|]+', '', text)
    text = re.split(r'\s*\|\s*|统一社会|纳税人|税号|识别号|地址|开户|销售方|购买方', text)[0]
    return re.sub(r'\s+', '', text).strip(' :：.。，,').replace('(', '（').replace(')', '）')[:60]


def _pointless(rows, total, words):
    """Net and tax (in cents) from the row 合计 when the recognition has lost a decimal point: ¥14178 for ¥141.78. The digits
    are taken only when net and tax then come to the total to the cent, so nothing is guessed."""
    for row in rows:
        line = re.sub(r'\s', '', ' '.join(c.text for c in row))
        if '价税' in line or '小写' in line or '%' in line:
            continue
        found = re.findall(r'¥(-?[\d,]+)(\.\d{2})?(?![\d.])', line)
        if len(found) != 2 or all(point for _, point in found):
            continue
        net, tax = (int(re.sub(r'\D', '', whole + point)) for whole, point in found)
        if any(net + tax == wanted for wanted in (total, words) if wanted):
            return net, tax
    return None


def _plain(name):
    return unicodedata.normalize('NFKC', name)


def understand(page, file='', number=1):
    """What an invoice says, with everything that could be held against something else checked."""
    out, rows = Invoice(file, number), page.rows
    text = '\n'.join(' | '.join(c.text for c in row) for row in rows)
    flat = re.sub(r'[ \t]', '', text)
    if japanese_bills.fits(flat):
        return japanese_bills.understand(page, out, LOOK, CHECKED)
    if not re.search(r'发票|价税合计|税额|票据|收据|小票|行程单|客票', flat):
        out.state, out.why = UNKNOWN, ['不像发票，没有读取金额']
        return out
    # -- number and day
    cells = [(r, c) for r, row in enumerate(rows) for c in row]
    found = re.search(r'发票号码?\W{0,8}(\d{8,20})', flat) or re.search(r'号码\W{0,8}(\d{8,20})', flat) or re.search(r'(?<!\d)(\d{20})(?!\d)', flat) or re.search(r'N[oOº]\W{0,4}(\d{8})(?!\d)', flat)
    if found:
        out.number = found[1]
        if any(c.unsure and found[1] in scanning.digits(re.sub(r'\s', '', c.text)) for _, c in cells):
            out.unsure.add('number')
            out.why.append('发票号码两次识别不一致')
        if len(out.number) not in (8, 20):
            out.unsure.add('number')
            out.why.append(f'发票号码有 {len(out.number)} 位，应为 8 位或 20 位')
    else:
        out.unsure.add('number')
        out.why.append('没有找到发票号码')
    if page.coarse:
        out.unsure |= {'number', 'day', 'seller', 'buyer'}
        out.why.append('图片太小，号码、日期和名称请对照原件')
    shape = r'(20\d\d)\s*[年./-]\s*(\d{1,2})\s*[月./-]\s*(\d{1,2})'
    found = re.search(r'开票日期\W{0,8}' + shape, flat) or re.search(shape, flat)
    if found:
        try:
            out.day = date(*map(int, found.groups()))
            if out.day > date.today():
                out.why.append('开票日期在今天之后')
        except ValueError:
            out.unsure.add('day')
            out.why.append('开票日期没有读清')
        if any(c.unsure and re.search(shape, c.text) and re.sub(r'\D', '', found[0])[-8:] in re.sub(r'\D', '', c.text) for _, c in cells):
            out.unsure.add('day')
            out.why.append('开票日期两次识别不一致')
    else:
        out.unsure.add('day')
        out.why.append('没有读到开票日期')
    # -- the two parties: the buyer stands on the left or above
    parties = [(r, c.left, _name(m)) for r, c in cells for m in re.split(r'(?<!项目)(?<!货物)(?<!服务)名\s*称\s*[:：.。]?', re.sub(r'\s+', '', c.text))[1:] if not re.search(r'项目|货物|规格', c.text)]
    parties = [(r, x, n) for r, x, n in parties if len(n) >= 4]
    if not parties:  # the name is a cell of its own behind its label
        parties = [(r, row[i + 1].left, _name(row[i + 1].text)) for r, row in enumerate(rows) for i, c in enumerate(row[:-1]) if re.fullmatch(r'(?:.{0,4}方)?名\s*称\s*[:：]?', re.sub(r'\s', '', c.text))]
    parties.sort(key=lambda p: (p[0], p[1]))
    out.buyer, out.seller = [*(p[2] for p in parties[:2]), '', ''][:2]
    for word, key in (('销售方', 'seller'), ('购买方', 'buyer')):
        found = re.search(word + r'(?:信息)?名称\W{0,3}([^\n|]{4,40})', flat)
        if found:
            setattr(out, key, _name(found[1]))
    for key, word in (('seller', '销售方'), ('buyer', '购买方')):
        value = getattr(out, key)
        if not value:
            out.unsure.add(key)
            out.why.append(f'{word}名称没有读到')
        elif any(c.shaky and value in _name(re.split(r'名\s*称', c.text)[-1]) for _, c in cells):
            out.unsure.add(key)
            out.why.append(f'{word}名称两次识别不一致')
    # -- the amounts
    amounts = {}  # cents -> is there a reading of it that both passes agree on
    for _, c in cells:
        for m in _MONEY.findall(c.text):
            amounts[cents(m)] = amounts.get(cents(m), False) or not c.unsure

    def first(pattern):
        found = re.search(pattern + r'\D{0,6}?(-?[\d,]+\.\d{2})(?!\d)', flat)
        return cents(found[1]) if found else None
    out.total = first(r'小写[)）]?') if '小写' in flat else first(r'价税合计')
    spelled = []  # only a cell that is an amount in words from its beginning to its end; a part of one would be another amount
    for _, c in cells:
        bare = re.sub(r'[\s⊗ⓧ〇]|^.*大写\W*|人民币|\W+$|^\W+', '', c.text)
        if _WORDS.fullmatch(bare) and from_words(bare):
            spelled.append(from_words(bare))
    out.words = max(spelled, default=None)
    if out.total is None:
        out.total = first(r'(?:实付|实收|应付|合计|总计|总额|票价)(?:金额)?')
    nets = []
    for row in rows:
        line = re.sub(r'\s', '', ' '.join(c.text for c in row))
        if re.search(r'合\W{0,6}计', line) and '价税' not in line:
            nets = [cents(m) for c in row for m in _MONEY.findall(c.text)][:2] or nets
    if not nets:  # the two signs of 合计 stand far apart and get lost; the row is the one with exactly two amounts with ¥ before the total
        for row in rows:
            line = re.sub(r'\s', '', ' '.join(c.text for c in row))
            if re.search(r'小写|价税', line):
                break
            if len(re.findall(r'¥-?[\d,]+\.\d{2}(?!\d)', line)) == 2 and '%' not in line:
                nets = [cents(m) for c in row for m in _MONEY.findall(c.text)][:2]
    if out.total is None and out.words and re.search(rf'小写[)）]?\D{{0,6}}{out.words}(?!\d)', flat.replace(',', '')):
        out.total = out.words  # the point is lost, the digits are those of the amount in words
    if len(nets) < 2 and (out.total or out.words):
        nets = _pointless(rows, out.total, out.words) or nets
    if nets:
        out.net, out.tax = nets[0], nets[1] if len(nets) > 1 else None
    if out.tax is None and re.search(r'免税|不征税', flat):
        out.tax = 0
    if out.net is not None and out.tax is None and out.net == out.total:
        out.tax = 0
    # -- what speaks for the total
    target, fits = out.total, []
    if target is None and out.words and out.net is not None and out.net + (out.tax or 0) == out.words:
        target = out.total = out.words
        fits.append('words')
    if target is None:
        out.unsure.add('total')
        out.why.append('没有读到价税合计')
    else:
        if out.words is not None:
            if out.words == target:
                fits.append('words')
            else:
                out.why.append(f'大写是 {out.words / 100:,.2f}，小写是 {target / 100:,.2f}')
                out.unsure.add('total')
        if out.net is not None and out.tax is not None:
            if out.net + out.tax == target:
                fits.append('sum')
            else:
                out.why.append(f'金额 {out.net / 100:,.2f} 加税额 {out.tax / 100:,.2f} 不等于价税合计 {target / 100:,.2f}')
                out.unsure |= {'net', 'tax', 'total'}
        elif re.search(r'税额', flat):
            out.why.append('金额或税额没有读到')
            out.unsure |= {'net', 'tax'}
        if not fits:
            out.why.append('价税合计没有别的数字可以核对')
            out.unsure.add('total')
        if not amounts.get(target, 'words' in fits and 'sum' in fits) and len(set(fits)) < 2:
            out.why.append('价税合计两次识别不一致')
            out.unsure.add('total')
    rates = Counter(float(m) for m in re.findall(r'(?<![\d.])(\d{1,2}(?:\.5)?)%', flat) if float(m) in RATES)
    if out.net and out.tax is not None:
        fitting = [r for r in rates if abs(out.net * r / 100 - out.tax) <= 5]
        if fitting:
            out.rate = fitting[0]
        elif len(rates) == 1:
            out.why.append(f'税率 {next(iter(rates)):g}% 和税额对不上')
            out.unsure |= {'net', 'tax'}
    lines = []
    for row in rows:
        line = ' '.join(c.text for c in row)
        here = [cents(m) for c in row for m in _MONEY.findall(c.text)]
        if re.search(r'\d%', line) and len(here) >= 2:
            lines.append((here[-2], here[-1]))
    # a line may be lost in the recognition, so this only counts where the total is not proven in two ways
    if len(set(fits)) < 2 and lines and out.net is not None and out.tax is not None and (sum(a for a, _ in lines), sum(b for _, b in lines)) != (out.net, out.tax):
        off = abs(sum(b for _, b in lines) - out.tax)
        if sum(a for a, _ in lines) != out.net or off > len(lines):
            out.why.append(f'各行金额加起来是 {sum(a for a, _ in lines) / 100:,.2f}，合计写的是 {out.net / 100:,.2f}' if sum(a for a, _ in lines) != out.net else '各行税额加起来和合计不同')
            out.unsure |= {'net'}
    out.state = LOOK if out.why else CHECKED
    return out


class Billing:
    chooser = None  # finds the files of a step; set by work.py

    def _papers(self, args):
        """The pictures and PDFs of a step, with the text that a PDF has itself."""
        if args.get('path') and not args.get('files'):
            args = {**args, 'files': args['path']}
        paths = [p for p in self.chooser(args) if p.suffix.lower() == '.pdf' or p.suffix.lower() in scanning.PICTURES]
        if not paths:
            raise OfficeError('No picture and no PDF fits. Give "folder":"桌面\\\\发票" or "files":["a.pdf","b.jpg"]')
        if len(paths) > 300:
            raise OfficeError(f'{len(paths)} files are too many for one step. Take them by folder or with "name"')
        import pdftext
        layers = {}
        for path in paths:
            if path.suffix.lower() == '.pdf':
                try:
                    layers[path] = pdftext.read(path.read_bytes())
                except Exception:
                    pass
        return paths, layers

    def op_invoices(self, args):
        """One row for each invoice, with everything checked that can be held against something else."""
        import com
        paths, layers = self._papers(args)
        read, end = {}, time.monotonic() + PATIENCE
        while len(read) < len(paths) and time.monotonic() < end:
            left = [p for p in paths if p not in read]
            read.update(scanning.read(left, com.check, layers=layers))
        late, listed, failed = [p for p in paths if p not in read], [], []
        for path in paths:
            pages = read.get(path)
            if isinstance(pages, str):
                failed.append(Invoice(path.name, state=UNKNOWN, why=[pages]))
            elif pages is not None:
                got = [understand(page, path.name, n) for n, page in enumerate(pages, 1)]
                known = [i for i in got if i.state != UNKNOWN]
                listed += known or got[:1]
        if late:
            raise OfficeError(f'{len(late)} of {len(paths)} files are not read yet, nothing was written. Send the same step again, it goes on from there')
        listed += failed
        seen, own = {}, _name(str(args.get('buyer') or ''))
        for one in listed:
            # two Japanese sellers may both have a number 001
            key = (one.number, one.seller) if one.currency == 'JPY' else one.number
            if one.number and key in seen:
                one.state = TWICE
                one.why.insert(0, f'和 {seen[key]} 是同一个发票号码')
            elif one.number:
                seen[key] = one.file + (f' 第 {one.page} 页' if one.page > 1 else '')
            if own and one.state != UNKNOWN and _plain(one.buyer) != _plain(own):
                one.why.append(f'抬头是“{one.buyer or "没读到"}”，应为“{own}”')
                one.unsure.add('buyer')
                one.state = LOOK if one.state == CHECKED else one.state
        book = self.attach(args.get('book')) if self._books() else None
        if book is None:
            self.op_new({})
            book = self.attach(None)
        first = book.Worksheets(1)
        name = str(args.get('to') or args.get('new_sheet') or '发票清单')
        empty = self._own(first) and book.Worksheets.Count == 1 and self.app.WorksheetFunction.CountA(first.Cells) == 0
        sheet = self.new_sheet(book, name)
        if empty:
            first.Delete()
        japanese = any(one.currency == 'JPY' for one in listed)
        names = ['文件', '发票号码', '开票日期', '销售方', '购买方', '金额', '税额', '价税合计', '税率', '核对', '说明']
        fields = ['', 'number', 'day', 'seller', 'buyer', 'net', 'tax', 'total', '', '', '']
        value = lambda c: None if c is None else c / 100
        table = [[one.file + (f' 第 {one.page} 页' if one.page > 1 else ''), one.number, tables.serial(datetime(one.day.year, one.day.month, one.day.day)) if one.day else None,
                                         one.seller, one.buyer, value(one.net), value(one.tax), value(one.total), None if one.rate is None else one.rate / 100, one.state, '；'.join(one.why)] for one in listed]
        looks = ['', '@', 'yyyy-mm-dd', '', '', '#,##0.00', '#,##0.00', '#,##0.00', '0.#%', '', '']
        if japanese:  # behind the others, so that every column keeps its place
            names += ['币种', '单据', '登録番号']
            fields += ['', '', 'registration']
            looks += ['', '', '@']
            table = [[*row, one.currency if one.state != UNKNOWN or one.total else '', one.kind or ('发票' if one.state != UNKNOWN else ''), one.registration] for row, one in zip(table, listed)]
        self.write_table(sheet, names, table, looks=looks)
        for r, one in enumerate(listed, 2):
            if one.currency == 'JPY':
                sheet.Range(sheet.Cells(r, 6), sheet.Cells(r, 8)).NumberFormat = '#,##0'
            if one.state != CHECKED:
                sheet.Cells(r, 10).Interior.Color = _RED if one.state == TWICE else _YELLOW
            for c, key in enumerate(fields, 1):
                if key and key in one.unsure:
                    sheet.Cells(r, c).Interior.Color = _YELLOW
        self.origin(sheet, '来源：由图片和 PDF 识别。“已核对”表示大小写、金额加税额与价税合计互相吻合（日文单据：小計加消費税与合計吻合）；黄色的请对照原件')
        self.source = str(sheet.Name)
        count = Counter(one.state for one in listed)
        good = [one for one in listed if one.state == CHECKED]
        bad = [one for one in listed if one.state != CHECKED]
        sums = []
        for money in dict.fromkeys(one.currency for one in good or listed):  # yen and yuan are never added up
            some = [one for one in good if one.currency == money]
            sums.append(f'{sum(o.total or 0 for o in some) / 100:,.2f} (net {sum(o.net or 0 for o in some) / 100:,.2f}, tax {sum(o.tax or 0 for o in some) / 100:,.2f})' + (f' {money}' if japanese else ''))
        return (f'{len(listed)} invoices from {len(paths)} files are on the new sheet "{sheet.Name}" of "{book.Name}": '
                + ', '.join(f'{k} {n}' for k, n in count.items()) + f'. The checked ones come to {" and ".join(sums)}'
                + (f'. Tell the user to compare these with the originals, their figures are NOT certain and not in that sum:\n'
                   + '\n'.join(f'- {o.file}{f" page {o.page}" if o.page > 1 else ""}: {o.state}, {"；".join(o.why)}' for o in bad[:30]) + (f'\n... {len(bad) - 30} more, see the sheet' if len(bad) > 30 else '') if bad else ''))

    def _picture_table(self, path, args):
        """The table on a picture or a scanned page as a sheet, with the unsure figures marked."""
        import com
        read = scanning.read([path], com.check).get(path)
        if isinstance(read, str) or not read:
            raise OfficeError(read or f'{path.name} could not be read in time')
        at = int(tables.to_number(args.get('page')) or 1)
        if not 1 <= at <= len(read):
            raise OfficeError(f'{path.name} has {len(read)} pages')
        rows, unsure = scanning.grid(read[at - 1])
        if not rows:
            raise OfficeError(f'There is no table on {path.name}. Read its words with {{"verb":"files","op":"read"}}')
        if self._books() and not truthy(args.get('new')):
            book = self.attach(args.get('book'))
        else:
            self.op_new({})
            book = self.attach(None)
        sheet = self.new_sheet(book, args.get('sheet') or args.get('name') or Path(path).stem)
        body = [[self._figure(v) if r else v for v in row] for r, row in enumerate(rows)]
        self.put(sheet, 1, 1, body)
        self.dress(sheet, 1, 1, len(body), len(body[0]))
        for r, c in unsure:
            sheet.Cells(r + 1, c + 1).Interior.Color = _YELLOW
        wrong = self._adds_up(body)
        if read[at - 1].unread:
            self.notes.append(f'{read[at - 1].unread} places on the picture look like writing but could not be read, so words or figures may be MISSING in the table; tell the user')
        if not all(str(v).strip() for v in rows[0]):
            self.notes.append('The first row of the picture has empty cells: some headers may not have been read, tell the user to compare them')
        self.source = str(sheet.Name)
        if len(read) > 1:
            self.notes.append(f'{path.name} has {len(read)} pages, this is page {at}. Give "page" for another one')
        cells = ', '.join(f'{chr(65 + c) if c < 26 else c + 1}{r + 1}' for r, c in sorted(unsure)[:20])
        return (f'The table on {path.name} is on the new sheet "{sheet.Name}": {len(body)} rows, {len(body[0])} columns. It was recognised from a picture. '
                + (f'{len(unsure)} figures are unsure and yellow ({cells}); tell the user to compare them with the original. ' if unsure else 'Both readings agree on all figures. ')
                + ('; '.join(wrong) + '. ' if wrong else '') + '\n' + self.op_look({'sheet': str(sheet.Name)}))

    @staticmethod
    def _figure(text):
        """A recognised cell as a number where it is one; codes with a zero in front and long numbers stay text."""
        plain = text.replace('¥', '').replace(',', '').strip()
        if re.fullmatch(r'-?(?:0|[1-9]\d{0,14})(?:\.\d+)?', plain):
            return float(plain) if '.' in plain else int(plain)
        if re.fullmatch(r'\d+(?:\.\d+)?%', plain):
            return float(plain[:-1]) / 100
        return ("'" + text) if re.fullmatch(r'0\d+|\d{16,}', plain) else text

    @staticmethod
    def _adds_up(rows):
        """Whether the row with the total fits the rows above it."""
        out = []
        for r, row in enumerate(rows):
            if r > 1 and re.match(r'\s*(?:合\s*计|总\s*计)', str(row[0])):
                for c, value in enumerate(row):
                    above = [line[c] for line in rows[1:r]]
                    if isinstance(value, (int, float)) and len(above) > 1 and all(isinstance(v, (int, float)) for v in above) and abs(sum(above) - value) > .006:
                        out.append(f'Column "{rows[0][c]}" adds up to {sum(above):,.2f}, but its total says {value:,.2f}: a figure is misread or the original is wrong, tell the user')
        return out
