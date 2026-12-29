"""Charts for PowerPoint, written straight into a file of one slide that PowerPoint then inserts.

They are ordinary charts the user can edit, with their own small workbook. Going through PowerPoint's own interface
instead starts a second Excel for each chart and takes about ten seconds, when it does not hang.
"""
import io
import posixpath
from xml.dom import minidom
from xml.sax.saxutils import escape, quoteattr
import zipfile

from com import OfficeError
from tables import below

C = 'http://schemas.openxmlformats.org/drawingml/2006/chart'
A = 'http://schemas.openxmlformats.org/drawingml/2006/main'
R = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
P = 'http://schemas.openxmlformats.org/package/2006'
POINT = 12700
KINDS = ('column', 'stacked', 'stacked100', 'bar', 'stackedbar', 'line', 'area', 'stackedarea', 'pie', 'doughnut',
         'radar')


def _letters(n):
    out = ''
    while n:
        n, rest = divmod(n - 1, 26)
        out = chr(65 + rest) + out
    return out


def _workbook(x, y):
    """The numbers of the chart as the smallest workbook Excel opens."""
    def cell(row, col, value):
        spot = f'{_letters(col)}{row}'
        return ('' if value is None else f'<c r="{spot}"><v>{value!r}</v></c>' if isinstance(value, (int, float))
                else f'<c r="{spot}" t="inlineStr"><is><t xml:space="preserve">{escape(str(value))}</t></is></c>')
    rows = [[None, *y]] + [[name, *[values[i] for values in y.values()]] for i, name in enumerate(x)]
    data = ''.join(f'<row r="{r}">' + ''.join(cell(r, c, v) for c, v in enumerate(row, 1)) + '</row>'
                   for r, row in enumerate(rows, 1))
    main, out = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main', io.BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as pack:
        pack.writestr('[Content_Types].xml',
                      f'<?xml version="1.0" encoding="UTF-8"?><Types xmlns="{P}/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                      '<Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                      '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>')
        pack.writestr('_rels/.rels', f'<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="{P}/relationships"><Relationship Id="rId1" Type="{R}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        pack.writestr('xl/workbook.xml', f'<?xml version="1.0" encoding="UTF-8"?><workbook xmlns="{main}" xmlns:r="{R}"><sheets><sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets></workbook>')
        pack.writestr('xl/_rels/workbook.xml.rels',
                      f'<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="{P}/relationships"><Relationship Id="rId1" Type="{R}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>')
        pack.writestr('xl/worksheets/sheet1.xml',
                      f'<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="{main}"><sheetData>{data}</sheetData></worksheet>')
    return out.getvalue()


def _fill(colour):
    return f'<a:solidFill><a:srgbClr val="{colour.lstrip("#").upper()}"/></a:solidFill>'


def _type(size, colour, bold=False):
    return f'<c:txPr><a:bodyPr/><a:lstStyle/><a:p><a:pPr><a:defRPr sz="{round(size * 100)}" b="{int(bold)}">{_fill(colour)}</a:defRPr></a:pPr><a:endParaRPr lang="zh-CN"/></a:p></c:txPr>'


def chart_xml(kind, x, y, colours, *, title='', form='#,##0', ink='#191919', soft='#666666', rule='#e3e6ea', size=12):
    """The drawing of one chart. `y` is {name: values}."""
    round_, across, count = kind in ('pie', 'doughnut'), kind in ('bar', 'stackedbar'), len(x)
    stacked = {'stacked': 'stacked', 'stackedbar': 'stacked', 'stackedarea': 'stacked',
               'stacked100': 'percentStacked'}.get(kind)
    code = '0%' if kind == 'stacked100' else form
    labelled = len(y) == 1 and count <= 12 and kind in ('column', 'bar', 'line')
    cats = (f'<c:cat><c:strRef><c:f>Sheet1!$A$2:$A${count + 1}</c:f><c:strCache><c:ptCount val="{count}"/>'
            + ''.join(f'<c:pt idx="{i}"><c:v>{escape(str(n))}</c:v></c:pt>' for i, n in enumerate(x))
            + '</c:strCache></c:strRef></c:cat>')

    def labels(percent, colour, place='', under=()):
        shows = ''.join(f'<c:{part} val="{int(part == ("showPercent" if percent else "showVal"))}"/>'
                        for part in ('showLegendKey', 'showVal', 'showCatName', 'showSerName', 'showPercent',
                                     'showBubbleSize'))
        single = ''.join(f'<c:dLbl><c:idx val="{n}"/><c:numFmt formatCode={quoteattr(form)} sourceLinked="0"/><c:spPr><a:noFill/><a:ln><a:noFill/></a:ln></c:spPr>{_type(size, colour)}<c:dLblPos val="b"/>{shows}</c:dLbl>' for n in under)
        return (f'<c:dLbls>{single}<c:numFmt formatCode={quoteattr("0%" if percent else form)} sourceLinked="0"/><c:spPr><a:noFill/><a:ln><a:noFill/></a:ln></c:spPr>{_type(size, colour)}{place}'
                f'{shows}</c:dLbls>')
    series = ''
    for i, (name, values) in enumerate(y.items()):
        col = _letters(i + 2)
        series += f'<c:ser><c:idx val="{i}"/><c:order val="{i}"/><c:tx><c:strRef><c:f>Sheet1!${col}$1</c:f><c:strCache><c:ptCount val="1"/><c:pt idx="0"><c:v>{escape(str(name))}</c:v></c:pt></c:strCache></c:strRef></c:tx>'
        colour = colours[i % len(colours)]
        if kind in ('line', 'radar'):
            series += f'<c:spPr><a:ln w="28575" cap="rnd">{_fill(colour)}<a:round/></a:ln></c:spPr><c:marker><c:symbol val="none"/></c:marker>'
        elif round_:
            series += ''.join(f'<c:dPt><c:idx val="{n}"/><c:bubble3D val="0"/><c:spPr>{_fill(colours[n % len(colours)])}<a:ln w="19050">{_fill("#ffffff")}</a:ln></c:spPr></c:dPt>' for n in range(count))
        else:
            gap = f'<a:ln w="12700">{_fill("#ffffff")}</a:ln>' if stacked and kind != 'stackedarea' else ''
            series += (f'<c:spPr>{_fill(colour)}{gap}</c:spPr>'
                       + ('' if 'area' in kind else '<c:invertIfNegative val="0"/>'))
        if round_:
            series += labels(True, '#ffffff')
        elif labelled:
            series += labels(False, soft, f'<c:dLblPos val="{"t" if kind == "line" else "outEnd"}"/>',
                             [n for n, low in enumerate(below(values)) if low] if kind == 'line' else ())
        series += cats + f'<c:val><c:numRef><c:f>Sheet1!${col}$2:${col}${count + 1}</c:f><c:numCache><c:formatCode>General</c:formatCode><c:ptCount val="{count}"/>'
        series += (''.join(f'<c:pt idx="{n}"><c:v>{v!r}</c:v></c:pt>' for n, v in enumerate(values) if v is not None)
                   + '</c:numCache></c:numRef></c:val>' + ('<c:smooth val="0"/>' if kind == 'line' else '')
                   + '</c:ser>')
    ids = '' if round_ else '<c:axId val="111"/><c:axId val="222"/>'
    body = {
        'line': f'<c:lineChart><c:grouping val="standard"/><c:varyColors val="0"/>{series}<c:marker val="1"/>{ids}</c:lineChart>',
        'radar': f'<c:radarChart><c:radarStyle val="marker"/><c:varyColors val="0"/>{series}{ids}</c:radarChart>',
        'pie': f'<c:pieChart><c:varyColors val="1"/>{series}<c:firstSliceAng val="0"/></c:pieChart>',
        'doughnut': f'<c:doughnutChart><c:varyColors val="1"/>{series}<c:firstSliceAng val="0"/><c:holeSize val="58"/></c:doughnutChart>',
    }.get(kind) or (f'<c:areaChart><c:grouping val="{stacked or "standard"}"/><c:varyColors val="0"/>{series}{ids}</c:areaChart>' if 'area' in kind else
                    f'<c:barChart><c:barDir val="{"bar" if across else "col"}"/><c:grouping val="{stacked or "clustered"}"/><c:varyColors val="0"/>{series}<c:gapWidth val="60"/>'
                    f'<c:overlap val="{100 if stacked else -6}"/>{ids}</c:barChart>')
    axes = ''
    if not round_:
        grid = f'<c:majorGridlines><c:spPr><a:ln w="9525">{_fill(rule)}</a:ln></c:spPr></c:majorGridlines>'
        axes = (f'<c:catAx><c:axId val="111"/><c:scaling><c:orientation val="{"maxMin" if across else "minMax"}"/></c:scaling><c:delete val="0"/><c:axPos val="{"l" if across else "b"}"/>{grid if kind == "radar" else ""}'
                f'<c:numFmt formatCode="General" sourceLinked="0"/><c:majorTickMark val="none"/><c:minorTickMark val="none"/><c:tickLblPos val="low"/><c:spPr><a:ln w="9525">{_fill("#b8c0cc")}</a:ln></c:spPr>{_type(size, soft)}'
                f'<c:crossAx val="222"/><c:crosses val="autoZero"/><c:auto val="0"/><c:lblAlgn val="ctr"/><c:lblOffset val="100"/><c:noMultiLvlLbl val="0"/></c:catAx>'
                f'<c:valAx><c:axId val="222"/><c:scaling><c:orientation val="minMax"/></c:scaling><c:delete val="0"/><c:axPos val="{"b" if across else "l"}"/>{grid}<c:numFmt formatCode={quoteattr(code)} sourceLinked="0"/>'
                f'<c:majorTickMark val="none"/><c:minorTickMark val="none"/><c:tickLblPos val="nextTo"/><c:spPr><a:ln><a:noFill/></a:ln></c:spPr>{_type(size, soft)}<c:crossAx val="111"/>'
                f'<c:crosses val="{"max" if across else "autoZero"}"/><c:crossBetween val="{"midCat" if "area" in kind else "between"}"/></c:valAx>')
    head = (f'<c:title><c:tx><c:rich><a:bodyPr/><a:lstStyle/><a:p><a:pPr><a:defRPr sz="1400" b="1">{_fill(ink)}</a:defRPr></a:pPr><a:r><a:rPr lang="zh-CN" sz="1400" b="1">{_fill(ink)}</a:rPr><a:t>{escape(title)}</a:t></a:r></a:p></c:rich></c:tx>'
            '<c:overlay val="0"/></c:title><c:autoTitleDeleted val="0"/>') if title else '<c:autoTitleDeleted val="1"/>'
    legend = (f'<c:legend><c:legendPos val="b"/><c:overlay val="0"/>{_type(size, soft)}</c:legend>'
              if len(y) > 1 or round_ else '')
    return (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><c:chartSpace xmlns:c="{C}" xmlns:a="{A}" xmlns:r="{R}"><c:roundedCorners val="0"/><c:chart>{head}<c:plotArea><c:layout/>{body}{axes}</c:plotArea>{legend}'
            f'<c:plotVisOnly val="1"/><c:dispBlanksAs val="gap"/></c:chart><c:spPr><a:noFill/><a:ln><a:noFill/></a:ln></c:spPr>{_type(size, soft)}<c:externalData r:id="rId1"><c:autoUpdate val="0"/></c:externalData></c:chartSpace>')


def with_charts(package, charts, path):
    """Write the presentation `package` (one empty slide) to `path` with these charts on it: [(xml, workbook, (x, y, w, h) in points, name)]."""
    with zipfile.ZipFile(io.BytesIO(package)) as source, zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as out:
        for name in source.namelist():
            data = source.read(name)
            if name == '[Content_Types].xml':
                text = data.decode('utf-8')
                more = ('' if 'Extension="xlsx"' in text
                        else '<Default Extension="xlsx" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"/>')
                parts = ''.join(f'<Override PartName="/ppt/charts/chart{900 + i}.xml" ContentType="application/vnd.openxmlformats-officedocument.drawingml.chart+xml"/>' for i in range(len(charts)))
                at = text.index('>', text.index('<Types')) + 1
                data = (text[:at] + more + text[at:]).replace('</Types>', parts + '</Types>').encode('utf-8')
            elif name == 'ppt/slides/slide1.xml':
                frames = ''.join(
                    f'<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="{900 + i}" name={quoteattr(title or f"图表 {i + 1}")}/><p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr><p:xfrm><a:off x="{round(x * POINT)}" y="{round(y * POINT)}"/>'
                    f'<a:ext cx="{round(w * POINT)}" cy="{round(h * POINT)}"/></p:xfrm><a:graphic xmlns:a="{A}"><a:graphicData uri="{C}"><c:chart xmlns:c="{C}" xmlns:r="{R}" r:id="rId{900 + i}"/></a:graphicData></a:graphic></p:graphicFrame>'
                    for i, (_, _, (x, y, w, h), title) in enumerate(charts))
                data = data.decode('utf-8').replace('</p:spTree>', frames + '</p:spTree>', 1).encode('utf-8')
            elif name == 'ppt/slides/_rels/slide1.xml.rels':
                data = data.decode('utf-8').replace('</Relationships>',
                                                    ''.join(f'<Relationship Id="rId{900 + i}" Type="{R}/chart" Target="../charts/chart{900 + i}.xml"/>' for i in range(len(charts))) + '</Relationships>').encode('utf-8')
            out.writestr(name, data)
        for i, (xml, book, _, _) in enumerate(charts):
            out.writestr(f'ppt/charts/chart{900 + i}.xml', xml)
            out.writestr(f'ppt/embeddings/sheet{900 + i}.xlsx', book)
            out.writestr(f'ppt/charts/_rels/chart{900 + i}.xml.rels',
                         f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="{P}/relationships"><Relationship Id="rId1" Type="{R}/package" Target="../embeddings/sheet{900 + i}.xlsx"/></Relationships>')


def _children(node, *names):
    return [c for c in node.childNodes if c.localName in names]


def _relations(pack, part):
    """{id: (type, target)} of a part of a presentation."""
    folder, name = posixpath.split(part)
    try:
        page = minidom.parseString(pack.read(f'{folder}/_rels/{name}.rels'))
    except KeyError:
        return {}
    return {r.getAttribute('Id'): (r.getAttribute('Type'), r.getAttribute('Target') if r.getAttribute('TargetMode') == 'External'
                                   else posixpath.normpath(posixpath.join(folder, r.getAttribute('Target'))) if not r.getAttribute('Target').startswith('/')
                                   else r.getAttribute('Target')[1:]) for r in page.getElementsByTagName('Relationship')}


def _with_numbers(xml, x, y):
    """The drawing of a chart with other numbers. Colours, labels and all else stay."""
    page = minidom.parseString(xml)
    lines = [n for n in page.getElementsByTagName('*') if n.localName == 'ser']
    if not lines or any(_children(n, 'xVal', 'bubbleSize') for n in lines):
        raise OfficeError('The numbers of a scatter or bubble chart cannot be changed here. Make the chart new')

    def name_of(line):
        return ''.join(v.firstChild.data for t in _children(line, 'tx') for v in t.getElementsByTagName('*') if v.localName == 'v' and v.firstChild)
    if {name_of(n) for n in lines} >= set(y):  # each line keeps its own look
        lines, extra = [next(n for n in lines if name_of(n) == name) for name in y], [n for n in lines if name_of(n) not in y]
    else:
        lines, extra = lines[:len(y)], lines[len(y):]
    for line in extra:
        line.parentNode.removeChild(line)
    while len(lines) < len(y):
        line = lines[-1].cloneNode(True)
        for part in _children(line, 'spPr', 'dPt', 'extLst'):
            line.removeChild(part)
        lines[-1].parentNode.insertBefore(line, lines[-1].nextSibling)
        lines.append(line)
    prefix = lines[0].prefix or ''
    tag = f'{prefix}:' if prefix else ''
    space = f'xmlns:{prefix}="{C}"' if prefix else f'xmlns="{C}"'

    def made(text):
        return page.importNode(minidom.parseString(text.replace('<~', f'<{tag}').replace('</~', f'</{tag}').replace('>', f' {space}>', 1)).documentElement, True)
    count = len(x)
    for i, (line, (name, values)) in enumerate(zip(lines, y.items())):
        col = _letters(i + 2)
        for part, text in (('idx', i), ('order', i)):
            _children(line, part)[0].setAttribute('val', str(text))
        form = next((f.firstChild.data for v in _children(line, 'val') for f in v.getElementsByTagName('*') if f.localName == 'formatCode' and f.firstChild), 'General')
        new = {'tx': f'<~tx><~strRef><~f>Sheet1!${col}$1</~f><~strCache><~ptCount val="1"/><~pt idx="0"><~v>{escape(str(name))}</~v></~pt></~strCache></~strRef></~tx>',
               'cat': f'<~cat><~strRef><~f>Sheet1!$A$2:$A${count + 1}</~f><~strCache><~ptCount val="{count}"/>'
                      + ''.join(f'<~pt idx="{n}"><~v>{escape(str(v))}</~v></~pt>' for n, v in enumerate(x)) + '</~strCache></~strRef></~cat>',
               'val': f'<~val><~numRef><~f>Sheet1!${col}$2:${col}${count + 1}</~f><~numCache><~formatCode>{escape(form)}</~formatCode><~ptCount val="{count}"/>'
                      + ''.join(f'<~pt idx="{n}"><~v>{v!r}</~v></~pt>' for n, v in enumerate(values) if v is not None) + '</~numCache></~numRef></~val>'}
        for part, text in new.items():
            old = _children(line, part)
            if old:
                line.replaceChild(made(text), old[0])
            else:
                line.insertBefore(made(text), (_children(line, 'val') if part == 'cat' else _children(line, 'order')[0:1] and [_children(line, 'order')[0].nextSibling])[0])
        for holder in (line, *_children(line, 'dLbls')):  # points that are no longer there
            for point in _children(holder, 'dPt', 'dLbl'):
                if int(_children(point, 'idx')[0].getAttribute('val')) >= count:
                    holder.removeChild(point)
    return page.toxml('utf-8')


def rewrite(source, changes, path):
    """Copy a presentation to `path` with other numbers in some charts: {slide number: {shape id: (x, y)}}."""
    with zipfile.ZipFile(source) as pack:
        order = [n.getAttribute('r:id') for n in minidom.parseString(pack.read('ppt/presentation.xml')).getElementsByTagName('p:sldId')]
        parts, new = _relations(pack, 'ppt/presentation.xml'), {}
        for number, charts in changes.items():
            slide = parts[order[number - 1]][1]
            links = _relations(pack, slide)
            for frame in minidom.parseString(pack.read(slide)).getElementsByTagName('p:graphicFrame'):
                shape = int(frame.getElementsByTagName('p:cNvPr')[0].getAttribute('id'))
                found = [n for n in frame.getElementsByTagName('*') if n.localName == 'chart' and n.getAttribute('r:id')]
                if shape not in charts or not found:
                    continue
                part = links[found[0].getAttribute('r:id')][1]
                x, y = charts[shape]
                new[part] = _with_numbers(pack.read(part), x, y)
                books = [target for kind, target in _relations(pack, part).values() if kind.endswith('/package')]
                if not books or books[0] not in pack.namelist():
                    raise OfficeError('This chart is linked to a file of its own. Change the numbers there')
                new[books[0]] = _workbook(x, y)
        if sum(p.startswith('ppt/charts/') for p in new) != sum(map(len, changes.values())):
            raise OfficeError('The chart was not found in the file of the presentation')
        with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as out:
            for item in pack.infolist():
                out.writestr(item, new.get(item.filename, None) or pack.read(item.filename))
