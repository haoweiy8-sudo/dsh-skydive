"""The words of a PDF, page by page, without starting any program.

Reads what Office, browsers and LaTeX write: compressed objects, fonts with a table back to Unicode, and the common
Chinese and Japanese encodings. A PDF that is locked or uses something else raises Unreadable; then Word can try.
"""
import re
import zlib

MOST = 300_000_000  # bytes of unpacked data; a small file can hold a huge one
SPACE, DELIMS = b' \t\r\n\x0c\x00', b'()<>[]{}/%'
_TOKEN = re.compile(rb'[^ \t\r\n\x0c\x00()<>\[\]{}/%]+')
_OBJ = re.compile(rb'(?<!\d)(\d{1,10})[ \t\r\n]+(\d{1,5})[ \t\r\n]+obj\b')
_NUMBER = re.compile(rb'[+-]*(?:\d+\.?\d*|\.\d+)')
CODES = (('gbk', re.compile(r'GBK|GB-EUC|GBpc|GB-H|GB-V')), ('cp932', re.compile(r'RKSJ')),
         ('big5', re.compile(r'B5pc|ETen|HKscs')), ('euc_kr', re.compile(r'KSC')))
GLYPHS = {'space': ' ', 'period': '.', 'comma': ',', 'colon': ':', 'semicolon': ';', 'hyphen': '-', 'endash': '–',
          'emdash': '—', 'quoteright': '’', 'quoteleft': '‘', 'quotedblleft': '“', 'quotedblright': '”',
          'quotesingle': "'",
          'quotedbl': '"', 'parenleft': '(', 'parenright': ')', 'bracketleft': '[', 'bracketright': ']',
          'braceleft': '{', 'braceright': '}', 'slash': '/', 'backslash': '\\', 'percent': '%', 'dollar': '$',
          'numbersign': '#',
          'ampersand': '&', 'asterisk': '*', 'plus': '+', 'minus': '−', 'equal': '=', 'less': '<', 'greater': '>',
          'question': '?', 'exclam': '!', 'at': '@', 'underscore': '_', 'bar': '|', 'asciitilde': '~', 'bullet': '•',
          'fi': 'fi', 'fl': 'fl', 'ff': 'ff', 'ffi': 'ffi', 'ffl': 'ffl', 'zero': '0', 'one': '1', 'two': '2',
          'three': '3', 'four': '4', 'five': '5', 'six': '6', 'seven': '7', 'eight': '8', 'nine': '9'}


class Unreadable(ValueError):
    pass


class Name(str):
    pass


class Ref(tuple):
    pass


class Word(bytes):
    """An operator or keyword."""


class Reader:
    """Takes PDF objects out of bytes, one after the other."""

    def __init__(self, data, at=0):
        self.data, self.at = data, at

    def skip(self):
        data, end = self.data, len(self.data)
        while self.at < end:
            c = data[self.at]
            if c in SPACE:
                self.at += 1
            elif c == 37:  # % comment
                while self.at < end and data[self.at] not in b'\r\n':
                    self.at += 1
            else:
                return True
        return False

    def next(self):
        """One object, or None at the end."""
        if not self.skip():
            return None
        data, at = self.data, self.at
        c = data[at]
        if c == 47:  # /
            match = _TOKEN.match(data, at + 1)
            self.at = match.end() if match else at + 1
            text = (match[0] if match else b'')
            if b'#' in text:
                text = re.sub(rb'#([0-9a-fA-F]{2})', lambda m: bytes([int(m[1], 16)]), text)
            return Name(text.decode('latin-1'))
        if c == 40:
            return self.string()
        if c == 60:
            if data[at + 1:at + 2] == b'<':
                self.at += 2
                out = {}
                while True:
                    if not self.skip():
                        return out
                    if data[self.at:self.at + 2] == b'>>':
                        self.at += 2
                        return out
                    key, value = self.next(), self.value()
                    if isinstance(key, Name):
                        out[str(key)] = value
            end = data.find(b'>', at)
            end = len(data) if end < 0 else end
            self.at = end + 1
            text = re.sub(rb'[^0-9a-fA-F]', b'', data[at + 1:end])
            return bytes.fromhex((text + b'0' * (len(text) % 2)).decode())
        if c == 91:
            self.at += 1
            out = []
            while self.skip() and data[self.at] != 93:
                out.append(self.value())
            self.at += 1
            return out
        match = _TOKEN.match(data, at)
        if not match:
            self.at += 1
            return Word(data[at:at + 1])
        self.at, text = match.end(), match[0]
        if _NUMBER.fullmatch(text):
            text = re.sub(rb'^[+-]*(?=-)|^\+', b'', text)
            return float(text) if b'.' in text else int(text)
        return {b'true': True, b'false': False}.get(text, Word(text))

    def value(self):
        """Like next, and "12 0 R" is one reference."""
        got = self.next()
        if isinstance(got, int) and not isinstance(got, bool):
            back = self.at
            second = self.next()
            if isinstance(second, int) and self.next() == b'R':
                return Ref((got, second))
            self.at = back
        return got

    def string(self):
        data, at, deep, out = self.data, self.at + 1, 1, bytearray()
        end = len(data)
        while at < end:
            c = data[at]
            at += 1
            if c == 92 and at < end:
                c = data[at]
                at += 1
                if 48 <= c <= 55:
                    match = re.compile(rb'[0-7]{1,3}').match(data, at - 1)
                    at = match.end()
                    out.append(int(match[0], 8) & 255)
                elif c == 13:
                    at += data[at:at + 1] == b'\n'
                elif c != 10:
                    out.append({110: 10, 114: 13, 116: 9, 98: 8, 102: 12}.get(c, c))
                continue
            if c == 40:
                deep += 1
            elif c == 41:
                deep -= 1
                if not deep:
                    break
            out.append(c)
        self.at = at
        return bytes(out)


class Pdf:
    def __init__(self, data):
        if b'%PDF' not in data[:2048]:
            raise Unreadable('no PDF')
        self.data, self.spots, self.packed, self.cache, self.used = data, {}, {}, {}, 0
        for match in _OBJ.finditer(data):
            self.spots[int(match[1])] = match.end()  # the last one is the newest
        self.root = None
        trailers = [Reader(data, m.end()).next() for m in re.finditer(rb'\btrailer\b', data)]
        for number in list(self.spots):
            head = data[self.spots[number]:self.spots[number] + 400]
            if b'/ObjStm' in head or b'/XRef' in head:
                info = self.get(Ref((number, 0)))
                if isinstance(info, tuple):
                    if info[0].get('Type') == 'XRef':
                        trailers.append(info[0])
                    elif info[0].get('Type') == 'ObjStm':
                        self.unpack(number, *info)
        for info in trailers:
            if isinstance(info, dict):
                if 'Encrypt' in info:
                    raise Unreadable('locked')
                self.root = info.get('Root', self.root)
        self.fonts = {}

    def unpack(self, number, info, raw):
        body, count, first = self.plain(info, raw), self.get(info.get('N')), self.get(info.get('First'))
        head = Reader(body)
        for _ in range(count):
            own, where = head.next(), head.next()
            if isinstance(own, int) and own not in self.spots:
                self.packed[own] = (body, first + where)

    def get(self, value):
        """The object behind a reference. A stream is (dictionary, raw bytes)."""
        deep = 0
        while isinstance(value, Ref) and deep < 20:
            number, deep = value[0], deep + 1
            if number in self.cache:
                value = self.cache[number]
                continue
            if number in self.spots:
                reader = Reader(self.data, self.spots[number])
                value = reader.value()
                if isinstance(value, dict) and reader.skip() and self.data.startswith(b'stream', reader.at):
                    start = reader.at + 6
                    start += 2 if self.data[start:start + 2] == b'\r\n' else 1
                    size = value.get('Length')
                    size = self.get(size) if isinstance(size, Ref) and size[0] != number else size
                    if not isinstance(size, int) or self.data[start + size:start + size
                                                              + 20].strip(SPACE)[:9] != b'endstream':
                        size = self.data.find(b'endstream', start) - start
                    value = (value, self.data[start:start + max(0, size)])
            elif number in self.packed:
                body, at = self.packed[number]
                value = Reader(body, at).value()
            else:
                value = None
            self.cache[number] = value
        return value

    def plain(self, info, raw):
        """A stream without its compression."""
        filters, params = self.get(info.get('Filter')) or [], self.get(info.get('DecodeParms')) or []
        filters, params = (filters if isinstance(filters, list) else [filters],
                           params if isinstance(params, list) else [params])
        for i, name in enumerate(filters):
            name, extra = self.get(name), self.get(params[i]) if i < len(params) else None
            if name in ('FlateDecode', 'Fl'):
                unpack = zlib.decompressobj()
                try:
                    raw = unpack.decompress(raw, MOST - self.used)
                except zlib.error:
                    unpack = zlib.decompressobj(-15)
                    try:
                        raw = unpack.decompress(raw[2:], MOST - self.used)
                    except zlib.error:
                        return b''
                self.used += len(raw)
                if self.used >= MOST:
                    raise Unreadable('too large')
                if isinstance(extra, dict) and (self.get(extra.get('Predictor')) or 1) >= 10:
                    raw = self.rows_back(raw, self.get(extra.get('Columns')) or 1,
                                         (self.get(extra.get('Colors')) or 1) * (self.get(extra.get('BitsPerComponent'))
                            or 8))
            elif name in ('ASCII85Decode', 'A85'):
                import base64
                raw = base64.a85decode(raw.strip().removesuffix(b'~>').removeprefix(b'<~'), ignorechars=SPACE)
            elif name in ('ASCIIHexDecode', 'AHx'):
                raw = bytes.fromhex(re.sub(rb'[^0-9a-fA-F]', b'', raw.partition(b'>')[0]).decode())
            else:
                return b''
        return raw

    @staticmethod
    def rows_back(data, columns, bits):
        step, wide, out, last = max(1, bits // 8), (columns * bits + 7) // 8, bytearray(), None
        last = bytearray(wide)
        for at in range(0, len(data), wide + 1):
            kind, row = data[at], bytearray(data[at + 1:at + 1 + wide])
            for i in range(len(row)):
                left, up, corner = row[i - step] if i >= step else 0, last[i], last[i - step] if i >= step else 0
                if kind == 1:
                    row[i] = row[i] + left & 255
                elif kind == 2:
                    row[i] = row[i] + up & 255
                elif kind == 3:
                    row[i] = row[i] + (left + up) // 2 & 255
                elif kind == 4:
                    p = left + up - corner
                    a, b, c = abs(p - left), abs(p - up), abs(p - corner)
                    row[i] = row[i] + (left if a <= b and a <= c else up if b <= c else corner) & 255
            out += row
            last = row + bytearray(wide - len(row))
        return bytes(out)

    # -- pages -----------------------------------------------------------------------------------------
    def pages(self):
        root = self.get(self.root)
        top = root.get('Pages') if isinstance(root, dict) else None
        if top is None:  # damaged: take every page there is
            found = [self.get(Ref((n, 0))) for n in sorted({*self.spots, *self.packed})]
            return [p for p in found if isinstance(p, dict) and p.get('Type') == 'Page']
        out, seen = [], set()

        def walk(ref, given):
            node = self.get(ref)
            if not isinstance(node, dict) or isinstance(ref, Ref) and ref in seen or len(out) > 20000:
                return
            if isinstance(ref, Ref):
                seen.add(ref)
            given = {**given, **{k: node[k] for k in ('Resources',) if k in node}}
            if 'Kids' in node:
                for kid in self.get(node['Kids']) or ():
                    walk(kid, given)
            else:
                out.append({**given, **node})
        walk(top, {})
        return out

    def text(self, page):
        content = self.get(page.get('Contents'))
        parts = content if isinstance(content, list) else [page.get('Contents')]
        body = b'\n'.join(self.plain(*got) for got in map(self.get, parts) if isinstance(got, tuple))
        out = Sheet(self)
        out.run(body, self.get(page.get('Resources')) or {}, (1, 0, 0, 1, 0, 0))
        return out.done()

    def font(self, resources, name):
        fonts = self.get(resources.get('Font')) or {}
        ref = fonts.get(name)
        key = ref if isinstance(ref, Ref) else (id(fonts), name)
        if key not in self.fonts:
            info = self.get(ref)
            self.fonts[key] = Font(self, info if isinstance(info, dict) else {})
        return self.fonts[key]


class Font:
    def __init__(self, pdf, info):
        get = pdf.get
        self.wide = info.get('Subtype') == 'Type0'
        self.table, self.lengths, self.code, self.unknown = {}, (2,) if self.wide else (1,), None, 0
        encoding = get(info.get('Encoding'))
        given = get(info.get('ToUnicode'))
        if isinstance(given, tuple):
            self.read_map(pdf.plain(*given))
        if self.wide:
            below = get((get(info.get('DescendantFonts')) or [None])[0]) or {}
            self.widths, self.usual = {}, get(below.get('DW')) or 1000
            listed, i = get(below.get('W')) or [], 0
            while i < len(listed):
                first, second = get(listed[i]), get(listed[i + 1]) if i + 1 < len(listed) else None
                if isinstance(second, list):
                    self.widths.update({first + n: get(w) for n, w in enumerate(second)})
                    i += 2
                elif i + 2 < len(listed):
                    if isinstance(first, int) and isinstance(second, int) and second - first < 70000:
                        self.widths.update(dict.fromkeys(range(first, second + 1), get(listed[i + 2])))
                    i += 3
                else:
                    break
            name = str(encoding) if isinstance(encoding, Name) else ''
            self.code = ('utf-16-be' if re.search(r'UCS2|UTF16', name)
                         else next((c for c, p in CODES if p.search(name)), None))
        else:
            first = get(info.get('FirstChar')) or 0
            self.widths = {first + i: get(w) for i, w in enumerate(get(info.get('Widths')) or ())}
            self.usual = 500
            self.scale = 1.0
            base = encoding.get('BaseEncoding') if isinstance(encoding, dict) else encoding
            self.plain = [bytes([i]).decode('mac_roman' if base == 'MacRomanEncoding' else 'cp1252', 'replace')
                          for i in range(256)]
            if isinstance(encoding, dict):
                at = 0
                for item in get(encoding.get('Differences')) or ():
                    if isinstance(item, int):
                        at = item
                    else:
                        if at < 256:
                            self.plain[at] = glyph(str(item))
                        at += 1
        matrix = get(info.get('FontMatrix'))
        self.unit = matrix[0] if info.get('Subtype') == 'Type3' and isinstance(matrix, list) and matrix else .001

    def read_map(self, body):
        """The table from codes to characters."""
        lengths = {len(m[1]) // 2 for part in re.findall(rb'begincodespacerange(.*?)endcodespacerange', body, re.S)
                   for m in re.finditer(rb'<([0-9a-fA-F]+)>\s*<[0-9a-fA-F]+>', part)}
        self.lengths = tuple(sorted(n for n in lengths if n)) or self.lengths

        def words(raw):
            return raw.decode('utf-16-be', 'ignore')
        for part in re.findall(rb'beginbfchar(.*?)endbfchar', body, re.S):
            reader = Reader(part)
            while (code := reader.next()) is not None:
                goal = reader.next()
                if isinstance(code, bytes) and isinstance(goal, bytes) and not isinstance(code, Word):
                    self.table[len(code), int.from_bytes(code)] = words(goal)
        for part in re.findall(rb'beginbfrange(.*?)endbfrange', body, re.S):
            reader = Reader(part)
            while (low := reader.next()) is not None:
                high, goal = reader.next(), reader.next()
                if not isinstance(low, bytes) or not isinstance(high, bytes):
                    continue
                first, last = int.from_bytes(low), int.from_bytes(high)
                if last - first > 70000:
                    continue
                if isinstance(goal, list):
                    for n, item in enumerate(goal[:last - first + 1]):
                        if isinstance(item, bytes):
                            self.table[len(low), first + n] = words(item)
                elif isinstance(goal, bytes) and goal:
                    start = int.from_bytes(goal)
                    for n in range(last - first + 1):
                        try:
                            self.table[len(low), first + n] = words((start + n).to_bytes(len(goal)))
                        except OverflowError:
                            break

    def read(self, raw):
        """[(text, width in thousandths, is a one-byte space)]"""
        out, at = [], 0
        if self.code in ('gbk', 'cp932', 'big5', 'euc_kr') and not self.table:
            while at < len(raw):
                size = 1 if raw[at] < 0x81 or self.code == 'cp932' and 0xA0 <= raw[at] < 0xE0 else 2
                out.append((raw[at:at + size].decode(self.code, 'ignore'), 1000 * size / 2, raw[at:at + size] == b' '))
                at += size
            return out
        while at < len(raw):
            size = next((n for n in self.lengths if (n, int.from_bytes(raw[at:at + n])) in self.table),
                        2 if self.wide else self.lengths[0])
            code = int.from_bytes(raw[at:at + size])
            text = self.table.get((size, code))
            if text is None:
                if self.wide:
                    text = raw[at:at + 2].decode('utf-16-be', 'ignore') if self.code == 'utf-16-be' else ''
                    self.unknown += not text
                else:
                    text = self.plain[code & 255]
            width = self.widths.get(code, self.usual)
            out.append((text, width if isinstance(width, (int, float)) else self.usual, size == 1 and code == 32))
            at += size
        return out


def glyph(name):
    name = name.partition('.')[0]
    if len(name) == 1:
        return name
    match = re.fullmatch(r'(?:uni|u)([0-9A-Fa-f]{4,6})', name)
    if match:
        try:
            return chr(int(match[1][:4] if name.startswith('uni') else match[1], 16))
        except ValueError:
            return ''
    return GLYPHS.get(name, '')


def times(a, b):
    return (a[0] * b[0] + a[1] * b[2], a[0] * b[1] + a[1] * b[3], a[2] * b[0] + a[3] * b[2], a[2] * b[1] + a[3] * b[3],
            a[4] * b[0] + a[5] * b[2] + b[4], a[4] * b[1] + a[5] * b[3] + b[5])


class Sheet:
    """Follows the drawing commands of one page and writes down the text with its line breaks."""

    def __init__(self, pdf):
        self.pdf, self.out, self.last, self.total, self.unknown = pdf, [], None, 0, 0

    def run(self, body, resources, base, deep=0):
        get, reader, stack, saved = self.pdf.get, Reader(body), [], []
        state = {'m': base, 'font': None, 'size': 1.0, 'tc': 0.0, 'tw': 0.0, 'tz': 1.0, 'tl': 0.0}
        tm = line = (1, 0, 0, 1, 0, 0)

        def show(raw):
            nonlocal tm
            font, size = state['font'], state['size']
            if font is None or not isinstance(raw, bytes):
                return
            before, text, moved = tm, [], 0.0
            for word, width, space in font.read(raw):
                text.append(word)
                moved += (width * font.unit * size + state['tc'] + (state['tw'] if space else 0)) * state['tz']
            tm = times((1, 0, 0, 1, moved, 0), tm)
            self.unknown += font.unknown
            font.unknown = 0
            self.put(''.join(text), times(before, state['m']), times(tm, state['m']), size)

        while (item := reader.next()) is not None:
            if not isinstance(item, Word):
                stack.append(item)
                if len(stack) > 2000:
                    del stack[:-10]
                continue
            op = bytes(item)
            try:
                if op == b'BT':
                    tm = line = (1, 0, 0, 1, 0, 0)
                elif op == b'Tf':
                    state['font'], state['size'] = self.pdf.font(resources, str(stack[-2])), float(stack[-1])
                elif op in (b'Td', b'TD'):
                    if op == b'TD':
                        state['tl'] = -stack[-1]
                    tm = line = times((1, 0, 0, 1, stack[-2], stack[-1]), line)
                elif op == b'Tm':
                    tm = line = tuple(map(float, stack[-6:]))
                elif op == b'T*':
                    tm = line = times((1, 0, 0, 1, 0, -state['tl']), line)
                elif op == b'Tj':
                    show(stack[-1])
                elif op in (b"'", b'"'):
                    if op == b'"':
                        state['tw'], state['tc'] = stack[-3], stack[-2]
                    tm = line = times((1, 0, 0, 1, 0, -state['tl']), line)
                    show(stack[-1])
                elif op == b'TJ':
                    for part in stack[-1]:
                        if isinstance(part, (int, float)):
                            tm = times((1, 0, 0, 1, -part / 1000 * state['size'] * state['tz'], 0), tm)
                        else:
                            show(part)
                elif op == b'Tc':
                    state['tc'] = stack[-1]
                elif op == b'Tw':
                    state['tw'] = stack[-1]
                elif op == b'Tz':
                    state['tz'] = stack[-1] / 100
                elif op == b'TL':
                    state['tl'] = stack[-1]
                elif op == b'cm':
                    state['m'] = times(tuple(map(float, stack[-6:])), state['m'])
                elif op == b'q':
                    if len(saved) < 200:
                        saved.append(dict(state))
                elif op == b'Q':
                    if saved:
                        state = saved.pop()
                elif op == b'Do' and deep < 8:
                    got = get((get(resources.get('XObject')) or {}).get(str(stack[-1])))
                    if isinstance(got, tuple) and got[0].get('Subtype') == 'Form':
                        own = get(got[0].get('Matrix'))
                        base_ = (times(tuple(map(float, own)), state['m']) if isinstance(own, list) and len(own) == 6
                                 else state['m'])
                        self.run(self.pdf.plain(*got), get(got[0].get('Resources')) or resources, base_, deep + 1)
                elif op == b'BI':  # a picture inside the commands
                    end = re.compile(rb'[ \r\n\t]EI(?=[ \r\n\t]|$)').search(body, reader.at)
                    reader.at = end.end() if end else len(body)
            except (IndexError, TypeError, ValueError):
                pass
            stack.clear()

    def put(self, text, start, end, size):
        """Add text; how far it is from the last one tells whether a space, a gap or a new line comes between."""
        if not text:
            return
        self.total += len(text)
        high = max(1.0, abs(size) * max(abs(start[1]), abs(start[3]), .01))
        if self.last is not None:
            x, y, big = self.last
            if abs(start[5] - y) > .5 * max(high, big) or start[4] < x - 3 * high and abs(start[4] - x) > high:
                gap = y - start[5]
                self.out.append('\n\n' if gap > 2.6 * max(high, big) else '\n')
            elif start[4] - x > 1.6 * high:
                self.out.append('\t')
            elif (start[4] - x > .22 * high and not (self.out and self.out[-1].endswith(' '))
                  and not text.startswith(' ')):
                self.out.append(' ')
        self.out.append(text)
        self.last = end[4], end[5], high

    def done(self):
        text = ''.join(self.out).replace('\x00', '').replace('\xa0', ' ')
        return re.sub(r'\n{3,}', '\n\n', re.sub(r'[ \t]+\n', '\n', text)).strip()


def read(data, check=lambda: None):
    """[text of each page]. Raises Unreadable when the file is locked or most characters have no known meaning."""
    try:
        pdf = Pdf(data)
        out, known, unknown = [], 0, 0
        for page in pdf.pages():
            check()
            sheet_text, sheet = '', None
            content = pdf.get(page.get('Contents'))
            parts = content if isinstance(content, list) else [page.get('Contents')]
            body = b'\n'.join(pdf.plain(*got) for got in map(pdf.get, parts) if isinstance(got, tuple))
            sheet = Sheet(pdf)
            sheet.run(body, pdf.get(page.get('Resources')) or {}, (1, 0, 0, 1, 0, 0))
            sheet_text = sheet.done()
            known, unknown = known + sheet.total, unknown + sheet.unknown
            out.append(sheet_text)
    except (RecursionError, MemoryError, KeyError, AttributeError, IndexError, TypeError, OverflowError) as error:
        raise Unreadable(type(error).__name__) from None
    if not out or unknown > max(5, .2 * (known + unknown)):
        raise Unreadable('letters without meaning')
    return out
