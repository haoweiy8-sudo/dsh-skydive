"""Japanese invoices and receipts (請求書, 領収書, 納品書) as facts. The Chinese ones are in billing.py.

They have no amount in words. What can be held against each other is: net and consumption tax against the total, the total at
the top against the one below the lines, the amounts of each rate against the tax, and the registration number's own form.
"""
from datetime import date
import re
import unicodedata

import scanning

KINDS = (('領収書', r'領\s*収\s*[書証]|レシート|領収いたしました'), ('納品書', r'納\s*品\s*(?:書|いたしま|申し上げ)'), ('見積書', r'見\s*積\s*書'),
         ('請求書', r'請\s*求\s*書|ご?請求(?:金額|額|申し上げ)'))
_JAPANESE = re.compile(r'請求書|領収[書証]|納品書|見積書|御中|消費税|適格|レシート|ご請求|税込|税抜')
_ERAS = {'令和': 2018, 'R': 2018, '平成': 1988, 'H': 1988}
_DAY = re.compile(r'(?:(?P<year>20\d\d)|(?P<era>令和|平成|(?<![A-Z])[RH])\s*(?P<n>\d{1,2}|元))\s*[年./-]\s*(?P<month>\d{1,2})\s*[月./-]\s*(?P<day>\d{1,2})')
_YEN = r'(?:[¥\\]\s*)?(-?\d{1,3}(?:[,.]\d{3})+|-?\d+)(?!\d|\s*%|[,.]\d)\s*(?:円|-)?'
_COMPANY = re.compile(r'(?:株式|有限|合同|合資)会社|\((?:株|有)\)|㈱|㈲|商店|事務所|協会|組合|法人|銀行|工房|食堂|薬局|書店')
_TOTAL_TOP = r'(?:ご?請求(?:金額|額)|お支払い?(?:金額|額)|領収金額|合計金額)'
_TOTAL = rf'(?:{_TOTAL_TOP}|総合計|税込合計|総額|合計\((?:税込|内税)\)|(?<![小総])合\s*計(?!\((?:税抜|税別)))'
_NET = r'(?:小\s*計|税抜(?:合計|金額|額)?|合計\((?:税抜|税別)\)|本体(?:価格|金額|合計)?)'
_TAX = r'(?:消費税(?:額|等)?(?:合計)?|内税額?|税額(?:合計)?)'


def fits(text):
    """Whether this is a Japanese paper about money and not a Chinese one."""
    return bool(_JAPANESE.search(text)) and not re.search(r'发票|价税合计|增值税|開票', text)


def _plain(text):
    text = re.sub(r'[ \t]+', '', unicodedata.normalize('NFKC', text.replace('´', "'"))).replace('￥', '¥')
    return re.sub(r"(?<=\d)[′'’‘`](?=\d{3})", ',', text)


def yen(text):
    return int(re.sub(r'[^\d-]', '', text))


def _after(label, lines):
    """The amounts behind a label, in the same row: [(amount, sure)]. A label in a row of headers has its amount below."""
    out = []
    for r, (text, cells) in enumerate(lines):
        for found in re.finditer(label, text):
            rest = text[found.end():]
            rest = re.split(r'\|(?=[^|\d¥\\]{2,}[:|])', rest)[0]
            rest = re.sub(r'\d{1,2}(?:\.\d)?%(?:対象)?|\((?:税込|税抜|内税|外税|税別)\)', '', rest)
            # the cell that is an amount and nothing else; one with a sign for yen before a mere number
            whole = [part for part in rest.split('|') if re.fullmatch(r'\W{0,2}' + _YEN, part)]
            amounts = [part for part in whole if re.search(r'[¥\\円]', part)] or whole[-1:] or [rest]
            amounts = re.findall(_YEN, amounts[0])
            if amounts:
                out.append((yen(amounts[0]), _sure(amounts[0], cells)))
            elif not re.search(r'\d', rest) and r + 1 < len(lines):  # the amount stands under its label
                at = next((c for c in cells if re.search(label, _plain(c.text))), None)
                below = [c for c in lines[r + 1][1] if at and min(c.right, at.right) > max(c.left, at.left) and re.fullmatch(_YEN, _plain(c.text))]
                if below:
                    out.append((yen(re.match(_YEN, _plain(below[0].text))[1]), not below[0].unsure))
    return out


def _sure(amount, cells):
    digits = scanning.digits(amount)
    return any(digits in scanning.digits(c.text) and not c.unsure for c in cells)


def _day(text):
    for found in _DAY.finditer(text):
        n = found['year'] and int(found['year']) or _ERAS[found['era']] + (1 if found['n'] == '元' else int(found['n']))
        try:
            return date(n, int(found['month']), int(found['day']))
        except ValueError:
            continue
    return None


def _name(text):
    text = re.sub(r'^(?:発行者|発行元|請求元|会社名|宛名|宛先|請求先|お客様名|氏名)[:：]?', '', _plain(text))
    text = re.split(r'御中|様$|様[|(]|殿$|〒|TEL|電話|登録番号', text)[0]
    return text.strip('|:：.。、,')[:60]


def understand(page, out, look, checked):
    """Fill `out` (an Invoice of billing.py; amounts there are in hundredths) with what the paper says."""
    lines = [(re.sub(r'(?<=\d,)\|(?=\d{3}(?!\d))', '', '|'.join(_plain(c.text) for c in row)), row) for row in page.rows]
    text = '\n'.join(line for line, _ in lines)
    out.currency = 'JPY'
    out.kind = next((kind for kind, words in KINDS if re.search(words, text[:400])), next((kind for kind, words in KINDS if re.search(words, text)), '請求書'))
    # -- number, registration number and day
    found = (re.search(r'(?:請求書?|領収[書証]?|納品書?|伝票|管理|見積書?|発行|レシート|文書)\s*(?:番号|No\.?|№|NO\.?)\W{0,4}([A-Za-z0-9][A-Za-z0-9\-/_]{2,24})', text)
             or re.search(r'(?<![A-Za-z録])(?:No\.?|№|NO\.?|番号)\W{0,4}([A-Za-z0-9][A-Za-z0-9\-/_]{2,24})', text))
    if found:
        out.number = found[1].rstrip('-_/')
        if any(c.unsure and scanning.digits(out.number) and scanning.digits(out.number) in scanning.digits(c.text) for _, row in lines for c in row):
            out.unsure.add('number')
            out.why.append('单据号码两次识别不一致')
    elif out.kind != '領収書':
        out.unsure.add('number')
        out.why.append('没有找到单据号码')
    found = re.search(r'(?<![A-Za-z])T\W{0,2}((?:\d[\s-]?){13})(?!\d)', text)
    if not found:  # the T is lost, but the thirteen digits prove themselves
        found = re.search(r'登録番号\W{0,4}(\d{13})(?!\d)', text)
        found = found if found and valid_registration(found[1]) else None
    if found:
        out.registration = 'T' + scanning.digits(found[1])
        doubtful = not any(not c.unsure and out.registration[1:] in scanning.digits(c.text) for _, row in lines for c in row)
        if doubtful and not valid_registration(out.registration):
            out.why.append('登録番号两次识别不一致，校验位也不对')
            out.unsure.add('registration')
    elif re.search(r'登録番号|適格', text):
        out.why.append('登録番号没有读清（应为 T 加 13 位数字）')
        out.unsure.add('registration')
    dated = [line for line, _ in lines if not re.search(r'期限|期日|支払日|振込日|有効|納期|引落', line)]
    named = [line for line in dated if re.search(r'発行日|請求日|領収日|日付|作成日|取引日|納品日', line)]
    out.day = next((d for line in (*named, *dated) if (d := _day(line))), None)
    if out.day is None:
        out.unsure.add('day')
        out.why.append('没有读到日期')
    elif out.day > date.today():
        out.why.append('日期在今天之后')
    # -- the two parties: the one that is addressed is the buyer, the other company is the seller
    cells = [c for _, row in lines for c in row]
    addressed = [c for c in cells if re.search(r'御中|様(?:$|[|(])|殿$', _plain(c.text))]
    if addressed:
        one = addressed[0]
        out.buyer = _name(one.text)
        if not out.buyer:  # 御中 stands in a cell of its own
            row = next(row for _, row in lines if one in row)
            left = [c for c in row if c.right <= one.left + 1]
            out.buyer = _name(left[-1].text) if left else ''
    firms = [c for c in cells if _COMPANY.search(_plain(c.text)) and c not in addressed and _name(c.text) != out.buyer
             and not re.search(r'振込先|銀行.*(?:支店|普通|当座)|口座', _plain(c.text))]
    if firms:
        out.seller = _name(firms[0].text)
    for key, word, what in (('seller', out.seller, '开票方'), ('buyer', out.buyer, '抬头')):
        if not word:
            out.unsure.add(key)
            out.why.append(f'{what}名称没有读到')
        elif any(c.shaky and word in _name(c.text) for c in cells):
            out.unsure.add(key)
            out.why.append(f'{what}名称两次识别不一致')
    if page.coarse:
        out.unsure |= {'number', 'day', 'seller', 'buyer'}
        out.why.append('图片太小，号码、日期和名称请对照原件')
    # -- the amounts
    body = [(re.sub(rf'{_TOTAL_TOP}(?=[^|]*T\d)', '', line), row) for line, row in lines]
    totals, nets, taxes = _after(_TOTAL, body), _after(_NET, body), _after(rf'(?<!税抜)(?<!税込){_TAX}', body)
    rates = {}  # rate -> (amount of that rate, tax)
    for line, _ in lines:
        found = re.search(rf'(8|10)%(?:\(軽減(?:税率)?\)|\*|※)?対象\W*{_YEN}(.*)', line)
        if found:
            tax = re.search(_YEN, re.sub(r'\d{1,2}%', '', found[3]))
            rates[int(found[1])] = yen(found[2]), yen(tax[1]) if tax else None
    total = max((t for t, _ in totals), default=None)
    counted = [t for t, _ in totals].count(total)
    net = next((n for n, _ in nets), None)
    split = [t for _, t in rates.values() if t is not None]
    tax = sum(split) if len(split) > 1 and sum(split) else next((t for t, _ in taxes), split[0] if split else None)
    if tax is None and net is None and re.search(r'非課税|不課税|免税', text):
        tax = 0
        net = total
    proofs = []
    if total is None and net is not None and tax is not None:
        out.why.append('没有读到合计金额，按小計加消費税算出来的')
        total = net + tax
        out.unsure.add('total')
    if total is None:
        out.unsure.add('total')
        out.why.append('没有读到合计金额')
    elif net is not None and tax is not None:
        if net + tax == total:
            proofs.append('sum')
        else:
            out.why.append(f'小計 {net:,} 加消費税 {tax:,} 不等于合计 {total:,}')
            out.unsure |= {'net', 'tax', 'total'}
    elif tax is not None and net is None:  # a receipt that only names the tax inside
        if any(abs(total - round(total / (1 + r / 100)) - tax) <= 1 for r in (8, 10)):
            net = total - tax
            proofs.append('sum')
        elif len(rates) > 1 and sum(a for a, _ in rates.values()) in (total, total - tax):
            net = total - tax
            proofs.append('sum')
        else:
            out.why.append(f'内含税额 {tax:,} 和合计 {total:,} 按 8% 或 10% 都对不上')
            out.unsure |= {'tax', 'total'}
    else:
        out.why.append('没有读到小計和消費税，合计没有别的数字可以核对')
        out.unsure.add('total')
    if 'sum' in proofs and net and tax:  # the tax is cut or rounded once for each rate
        if len(rates) < 2 and not any(abs(net * r / 100 - tax) <= 1.5 for r in (8, 10)) and not rates:
            # lines of both rates without being told apart; then the tax lies between the two
            if not net * .08 - 2 <= tax <= net * .10 + 2:
                out.why.append(f'消費税 {tax:,} 和小計 {net:,} 的比例不对')
                out.unsure |= {'net', 'tax'}
        for rate, (amount, own) in rates.items():
            if own is not None and min(abs(amount * rate / 100 - own), abs(amount * rate / (100 + rate) - own)) > 1.5:
                out.why.append(f'{rate}% 対象 {amount:,} 的消費税 {own:,} 对不上')
                out.unsure |= {'tax'}
        if len(rates) == 1:
            out.rate = next(iter(rates))
        elif not rates:
            out.rate = next((r for r in (10, 8) if abs(net * r / 100 - tax) <= 1.5), None)
    if total is not None and not proofs and counted < 2 and not any(sure for t, sure in totals if t == total):
        out.why.append('合计两次识别不一致')
        out.unsure.add('total')
    out.net, out.tax, out.total = (None if v is None else v * 100 for v in (net, tax, total))
    out.state = look if out.why else checked
    return out


def valid_registration(number):
    """Whether the first digit fits the other twelve, as in the number of every company. A sole trader has a number of another
    kind, so one that does not fit proves nothing by itself."""
    digits = scanning.digits(number)
    if len(digits) != 13:
        return False
    rest = [int(d) for d in reversed(digits[1:])]
    return int(digits[0]) == 9 - sum(d * (1 if n % 2 == 0 else 2) for n, d in enumerate(rest)) % 9
