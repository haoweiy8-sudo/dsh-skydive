"""Finished work that can be done again with one sentence, without a model: "把刚才的操作存成流程，叫月报", "用 4月.xlsx 跑月报".

While the steps on data and documents run, a short record of them is kept in memory. A flow is a part of this record under a
name, in flows.json beside the settings. Running it takes the same steps with the same questions to the user as before; a flow
is never an approval. Typed figures get the new values as far as they can be found (linking.py); the others are marked in the file.
"""
from datetime import datetime
import json
from pathlib import Path
import re

import byname
import com
from com import OfficeError
import linking
import options
import tables

LOOKING = frozenset('look read find calc check list help undo changes preview'.split())
READS = {'excel': ('open', 'import', 'invoices', 'combine', 'form'), 'word': ('open', 'new', 'fill', 'format', 'compare'), 'slides': ('open', 'new'), 'files': ()}
SOURCES = ('path', 'file', 'files', 'folder', 'template', 'like')
MOST_STEPS, MOST_FLOWS, MOST_RECORD = 60, 60, 400
_NUMERALS = '一二三四五六七八九十'
_MONTH = r'(?:1[0-2]|0?[1-9])'
_PERIOD = re.compile(rf'(?P<ym>(?<!\d)20\d\d[-年._/ ]?{_MONTH}(?!\d)月?(?:份)?)|(?P<m>(?<!\d){_MONTH}月(?:份)?|十[一二]?月(?:份)?|[一二三四五六七八九]月(?:份)?)'
                     r'|(?P<q>[QＱ][1-4]|第?[一二三四1-4]季度?)|(?P<w>第\d{1,2}周)|(?P<y>(?<!\d)20\d\d年?(?!\d))')
_RUN = r'(?:再)?(?:跑|运行|执行|启动|做|走|来|套用)(?:一下|一遍|一次|一个|个)?'
_ASK = r'(?:请|帮我|麻烦|给我|再|你|，|,|\s)*'
_SAVE = re.compile(rf'{_ASK}(?:把|将)?(?:刚才|刚刚|刚做|上面|上次|前面|这次|这些|这个|这套)[^，,。]{{0,14}}?(?:存|保存|另存|记|做|录|变)(?:成|为|作|下来作为)(?:一个|一键|个)*(?:的)?流程[\s，,。:：]*'
                   r'(?:名字)?(?:叫做?|名为|命名为|名称是|取名)?[\s:：]*[「“"\']?(?P<name>[^」”"\'，,。]{1,20})?[」”"\'。]?\s*', re.I)
_LIST = re.compile(rf'{_ASK}(?:看看|列出|查看|显示)?(?:我|现在)?(?:都)?(?:有|保存了|存了)?(?:哪些|什么|所有|全部|我的)(?:的)?(?:一键)?流程(?:有哪些)?|(?:一键)?流程(?:列表|有哪些)')
_DROP = re.compile(r'(?:请|帮我)*(?:删除|删掉|去掉)(?:这个)?流程[「“"\s]*(?P<a>[^」”"]+?)[」”"\s。]*|(?:请|帮我)*(?:把)?[「“"]?(?P<b>[^」”"]+?)[」”"]?(?:这个)?流程(?:删除|删掉|删了)(?:吧)?')


def _plain(text):
    return re.sub(r'[\s「」“”"\'。.!！]', '', str(text or '')).casefold()


class Store:
    def __init__(self, home):
        self.path = Path(home) / 'flows.json'

    def all(self):
        try:
            found = json.loads(self.path.read_text('utf-8'))
        except (OSError, ValueError):
            return {}
        return {str(k): v for k, v in found.items() if isinstance(v, dict) and isinstance(v.get('steps'), list)} if isinstance(found, dict) else {}

    def named(self, name):
        key = _plain(name)
        return next((n for n in self.all() if _plain(n) == key), None)

    def put(self, name, flow):
        from settings import _write
        _write(self.path, {**self.all(), name: flow})

    def drop(self, name):
        from settings import _write
        _write(self.path, {k: v for k, v in self.all().items() if k != name})


def command(phrase, store):
    """The step for a complete sentence about a flow, else None; then the model gets the sentence."""
    phrase = str(phrase or '').strip().rstrip('。.!！吧 ')
    if '流程图' in phrase or len(phrase) > 90:
        return None
    saved = _SAVE.fullmatch(phrase)
    if saved:
        return {'op': 'save', 'name': (saved['name'] or '').strip()}
    if _LIST.fullmatch(phrase):
        return {'op': 'list'}
    names = store.all()
    if not names:
        return None
    dropped = _DROP.fullmatch(phrase)
    if dropped and (name := store.named(dropped['a'] or dropped['b'])):
        return {'op': 'delete', 'name': name}
    for name in sorted(names, key=len, reverse=True):
        spelled = r'[「“"\']?' + r'\s*'.join(map(re.escape, re.sub(r'\s', '', name))) + r'[」”"\']?'
        flow = rf'(?:流程\s*)?{spelled}(?:的?(?:一键)?流程)?'
        if re.fullmatch(rf'{_ASK}{_RUN}\s*{flow}|{_ASK}{spelled}(?:一键)?流程', phrase, re.I):
            return {'op': 'run', 'name': name}
        found = (re.fullmatch(rf'{_ASK}(?:用|拿|对|以|给)\s*(?P<file>.+?)\s*(?:这个文件|这张表|这份)?[，,]?\s*(?:来|去)?{_RUN}\s*{flow}', phrase, re.I)
                 or re.fullmatch(rf'{_ASK}{_RUN}\s*{flow}[，,\s]*(?:用|文件(?:是|用|换成)?|数据用|换成)\s*(?P<file>.+)', phrase, re.I))
        if found:
            files = [f.strip(' 「」“”"') for f in re.split(r'\s*(?:、|，|,|\s和\s|(?<=xlsx)和|(?<=csv)和)\s*', found['file']) if f.strip()]
            return {'op': 'run', 'name': name, 'files': files}
    return None


def periods(text):
    return [(m.lastgroup, m[0]) for m in _PERIOD.finditer(str(text))]


def moved_on(old, new):
    """{old month, quarter or year: new one}, from the names of the old and the new file."""
    a, b = periods(old), periods(new)
    if not a or len(a) != len(b) or [k for k, _ in a] != [k for k, _ in b]:
        return {}
    out = {x: y for (_, x), (_, y) in zip(a, b) if x != y}
    for (kind, x), (_, y) in zip(a, b):  # 2026-03 in the name is also 3月 and 2026年3月 in a title
        if x == y or kind not in ('ym', 'm'):
            continue
        (y1, m1), (y2, m2) = _month(x), _month(y)
        if m1 and m2:
            shapes = [lambda y, m: f'{m}月', lambda y, m: f'{m:02}月', lambda y, m: ('十' * (m >= 10) + (_NUMERALS[m - 11] if m > 10 else '' if m == 10 else _NUMERALS[m - 1])) + '月']
            if y1 and y2:
                shapes += [lambda y, m: f'{y}年{m}月', lambda y, m: f'{y}年{m:02}月', lambda y, m: f'{y}-{m:02}', lambda y, m: f'{y}{m:02}', lambda y, m: f'{y}.{m:02}', lambda y, m: f'{y}/{m:02}', lambda y, m: f'{y}-{m}']
            for shape in shapes:
                out.setdefault(shape(y1, m1), shape(y2, m2))
    return out


def _month(text):
    text = text.replace('份', '').rstrip('月')
    if text and all(c in _NUMERALS for c in text):
        return None, 10 + (_NUMERALS.index(text[1]) + 1 if len(text) > 1 else 0) if text[0] == '十' else _NUMERALS.index(text) + 1
    found = re.fullmatch(r'(?:(20\d\d)\D?)?(\d{1,2})', text)
    return (int(found[1]) if found[1] else None, int(found[2])) if found else (None, None)


def renewed(value, periods_, names):
    """A step with the periods and names of today in it."""
    if isinstance(value, dict):
        return {renewed(k, periods_, names): renewed(v, periods_, names) for k, v in value.items()}
    if isinstance(value, list):
        return [renewed(v, periods_, names) for v in value]
    if not isinstance(value, str):
        return value
    if value in names:
        return names[value]
    for old, new in names.items():  # a sheet inside of a formula or range
        value = re.sub(rf"(?:'{re.escape(old)}'|(?<![\w']){re.escape(old)})!", lambda m: f"'{new}'!", value)
    if periods_:
        shape = '|'.join(rf'(?<!\d){re.escape(k)}(?!\d)' if k[-1].isdigit() else rf'(?<!\d){re.escape(k)}' for k in sorted(periods_, key=len, reverse=True))
        value = re.sub(shape, lambda m: periods_[m[0]], value)
    return value


def typed_figures(verb, args):
    """Sentences and cells with figures that were written by hand: they do not renew themselves."""
    out = []

    def words(value):
        for line in re.split(r'[\n。；;]', str(value)):
            bare = _PERIOD.sub('', line)
            bare = re.sub(r'\{\{?.*?\}\}?|第\s*\d+|^\s*\d+[.、)）]|^\s*#+', '', bare)
            if re.search(r'\d', bare):
                out.append(line.strip(' #*-|')[:70])

    def look(value, key=''):
        if isinstance(value, dict):
            if value.get('sheet') or value.get('range') or value.get('file'):
                return look({k: v for k, v in value.items() if k in ('title', 'caption')})
            for k, v in value.items():
                if k not in ('path', 'template', 'book', 'sheet', 'kind', 'style', 'font', 'color', 'at', 'size', 'top', 'number', 'number_format', 'slide', 'to', 'width', 'height'):
                    look(v, key if key in ('x', 'y', 'values', 'cells', 'rows') else k)
        elif isinstance(value, (list, tuple)):
            if value and all(isinstance(r, (list, tuple)) for r in value) and any(tables.is_number(v) for r in value for v in r):
                out.append('一张手工写进去的表：' + ' '.join(map(str, value[0]))[:50])
            else:
                for v in value:
                    look(v, key)
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            if key in ('y', 'values', 'cells', 'x', 'rows', 'data'):
                out.append(f'手工写进去的数字 {value}')
        elif isinstance(value, str):
            if not value.lstrip("'").startswith('='):
                words(value)
    if verb in ('word', 'slides') and args.get('op') in ('new', 'add', 'replace', 'table', 'chart', 'comment'):
        look({k: v for k, v in args.items() if k not in ('op', 'file', 'after', 'under', 'find', 'old', 'on')})
    elif verb == 'excel' and args.get('op') == 'write':
        look({k: args.get(k) for k in ('rows', 'data', 'values', 'value') if args.get(k) is not None}, 'rows')
        cells = args.get('cells')
        for v in cells.values() if isinstance(cells, dict) else ():
            look(v, 'cells')
    return list(dict.fromkeys(o for o in out if o))


class Flows:
    """The verb "flow". One for the whole session, as a part of Work."""

    def __init__(self, work, home):
        self.work, self.store = work, Store(home)
        self.record, self.running = [], False
        self.same = {}  # file -> number of the piece of work; a file that is saved under a new name stays the same piece

    # -- the record --------------------------------------------------------------------------------------
    def now(self):
        """What is open and which sheets were made here. Known already, no question to Office."""
        name = lambda tool, key: str(getattr(tool, key, None) or '')
        work = self.work
        return {'excel': name(work.excel, 'book'), 'word': name(work.word, 'file'), 'slides': name(work.slides, 'file'), 'sheets': set(getattr(work.excel, 'made', ()))}

    def note(self, verb, args, before, told):
        """Remember a step that has worked."""
        op = str(args.get('op') or args.get('action') or args.get('do') or '').lower()
        import sys
        aliases = getattr(sys.modules.get(type(getattr(self.work, verb)).__module__), 'ALIASES', {})
        op = aliases.get(op, op)
        if self.running or verb == 'grab' and str(args.get('to') or '') != 'excel':
            return
        if op == 'undo':
            at = next((i for i in range(len(self.record) - 1, -1, -1) if self.record[i]['verb'] == verb), None)
            if at is not None:
                del self.record[at]
            return
        if op in LOOKING and not (verb == 'mail' and op in ('list', 'find')) or args.get('preview'):
            return
        after = self.now()
        touched = set()
        for kind in ('excel', 'word', 'slides'):
            if kind == verb or verb in ('word', 'slides') and kind == 'excel' and re.search(r'"(?:sheet|chart|range)"', json.dumps(args, ensure_ascii=False)) or verb == 'grab' and kind == 'excel':
                old, new = before[kind].lower(), after[kind].lower()
                if new:
                    if op == 'save' and old in self.same:
                        self.same[new] = self.same[old]
                    touched.add(self.same.setdefault(new, len(self.same) + 1))
        self.record.append({'verb': verb, 'args': json.loads(json.dumps({**args, 'op': op} if op else args, ensure_ascii=False, default=str)), 'request': self.work.words(), 'touched': touched,
                            'before': before[verb] if verb in before else '', 'after': after.get(verb, ''), 'made': sorted(n for b, n in after['sheets'] - before['sheets'] if b.lower() == after['excel'].lower()) if op != 'save' else [], 'told': told[:200]})
        del self.record[:-MOST_RECORD]

    def desk(self, step, request):
        """Remember a step on the desktop."""
        if self.running:
            return
        self.record.append({'verb': 'desk', 'args': step, 'request': request, 'touched': set(), 'before': '', 'after': '', 'made': [], 'told': ''})
        del self.record[:-MOST_RECORD]

    def _part(self):
        """The steps of the last piece of work: the last request that did something, and those before it that it builds on."""
        if not self.record:
            return []
        groups = []
        for step in self.record:
            if not groups or groups[-1][0]['request'] != step['request']:
                groups.append([])
            groups[-1].append(step)
        part, touched = list(groups[-1]), set().union(*(s['touched'] for s in groups[-1]))
        for group in reversed(groups[:-1]):
            mine = set().union(*(s['touched'] for s in group))
            if mine & touched:
                part, touched = group + part, touched | mine
        return part

    # -- steps -------------------------------------------------------------------------------------------
    def do(self, args):
        name = {'': 'list', 'start': 'run', 'execute': 'run', 'remove': 'delete', 'record': 'save'}.get(str(args.get('op') or '').lower(), str(args.get('op') or '').lower())
        step = getattr(self, 'op_' + name, None)
        if step is None:
            raise OfficeError('Steps: save, run, list, show, delete')
        options.check('flow', name, args)
        return step(args)

    @staticmethod
    def line(step):
        import work
        args = step['args']
        if step['verb'] == 'desk':
            return byname.says(args)
        what = work.doing(step['verb'], args) or f'{step["verb"]} {args.get("op", "")}'
        about = next((str(args[k]) for k in ('path', 'to', 'new_sheet', 'title', 'folder', 'name') if isinstance(args.get(k), str) and args[k]), '')
        return what + (f' {Path(about).name[:30]}' if about and Path(about).name[:18] not in what else '')

    def op_list(self, args):
        there = self.store.all()
        if not there:
            return '还没有保存过流程。做完一件事以后说「把刚才的操作存成流程，叫月报」就行'
        return f'{len(there)} 个流程：\n' + '\n'.join(f'- {n}：{len(f["steps"])} 步' + (f'，用到 {"、".join(Path(i).name for i in f.get("inputs", ())[:3])}' if f.get('inputs') else '') for n, f in there.items()) + '\n说「跑一下流程名」，或者「用 4月.xlsx 跑流程名」'

    def _found(self, args):
        name = self.store.named(args.get('name') or args.get('text') or '')
        if name is None:
            there = '、'.join(self.store.all())
            raise OfficeError(f'没有叫「{args.get("name") or ""}」的流程。' + (f'现有：{there}' if there else '还没有保存过流程'))
        return name, self.store.all()[name]

    def op_show(self, args):
        name, flow = self._found(args)
        return f'流程「{name}」：\n' + '\n'.join(f'{n}. {self.line(s)}' for n, s in enumerate(flow['steps'], 1))

    def op_delete(self, args):
        name, _ = self._found(args)
        from guard import _DELETE_WORDS
        if not _DELETE_WORDS.search(self.work.words()):
            self.work.permit('delete', f'删除流程「{name}」')
        self.store.drop(name)
        return f'流程「{name}」已删除，做出来的文件都还在'

    def op_save(self, args):
        name = re.sub(r'\s+', ' ', str(args.get('name') or args.get('text') or '')).strip()[:20]
        part = self._part()
        if not part:
            raise OfficeError('这次打开以后还没有做过能存成流程的事。先做一遍，再保存')
        if len(part) > MOST_STEPS:
            raise OfficeError(f'刚才的工作有 {len(part)} 步，流程最多 {MOST_STEPS} 步')
        if not name:
            name = next((Path(str(s['args'].get('path'))).stem for s in reversed(part) if s['args'].get('op') == 'save' and s['args'].get('path')), '') or f'流程{len(self.store.all()) + 1}'
        gap = next((s['args']['what'] for s in part if s['verb'] == 'desk' and s['args']['op'] == 'gap'), None)
        if gap:
            raise OfficeError(f'刚才的操作里有一步是{gap}，下次没法照样重做，所以没有存。能用按钮或菜单做的话，换那种做法再存')
        desk = byname.tidied([s['args'] for s in part if s['verb'] == 'desk'])
        part = [s for s in part if s['verb'] != 'desk' or any(s['args'] is d for d in desk)]
        if any(s['verb'] == 'mail' and re.search(r'\d', str(s['args'].get('mail') or s['args'].get('mails') or s['args'].get('draft') or '')) for s in part):
            raise OfficeError('刚才的操作选了列表里的第几封邮件，下次那个位置是别的邮件，所以没有存。改用条件来选（发件人、主题、日期），再做一遍就能存')
        if part[0]['verb'] == 'files' and any(s['args'].get('op') == 'delete' for s in part):
            raise OfficeError('会删除文件的工作不能存成流程')
        steps, opened = [], set()
        for step in part:  # a workbook or document that was open already has to be opened by the flow itself
            verb, op, before = step['verb'], step['args'].get('op'), step['before']
            if verb in ('excel', 'word', 'slides') and before and before.lower() not in opened and op not in ('new', 'open', 'invoices', 'compare') and not (op in ('import', 'combine') and not Path(before).parent.name):
                if not Path(before).is_absolute():
                    raise OfficeError(f'「{Path(before).name}」还没有保存成文件，流程以后找不到它。先保存，再存成流程')
                steps.append({'verb': verb, 'args': {'op': 'open', 'path': before}, 'made': [], 'after': before})
                opened.add(before.lower())
            if step['after']:
                opened.add(step['after'].lower())
            steps.append({k: step[k] for k in ('verb', 'args', 'made', 'after')})
        inputs, made = [], set()
        for step in steps:
            for given in self._sources(step):
                if given.lower() not in made and given not in inputs:
                    inputs.append(given)
            target = step['args'].get('path') if step['args'].get('op') in ('save', 'export', 'new') else step['args'].get('to')
            if isinstance(target, str):
                made.add(target.lower())
        old = self.store.named(name)
        there = self.store.all()
        if old is None and len(there) >= MOST_FLOWS:
            raise OfficeError(f'已经有 {MOST_FLOWS} 个流程，先删掉不用的')
        if old is not None:
            self.work.permit('model', f'用刚才的操作替换已有的流程「{old}」')
            self.store.drop(old)
        written = any(s['verb'] in ('word', 'slides') for s in steps) and any(s['verb'] == 'excel' for s in steps)
        self.store.put(name, {'steps': steps, 'inputs': inputs, 'saved': f'{datetime.now():%Y-%m-%d}', 'sheets': linking.sheets_of(self.work.excel) if written else {}})
        typed = [t for s in steps for t in typed_figures(s['verb'], s['args'])]
        return (f'已保存流程「{name}」，共 {len(steps)} 步：' + '、'.join(dict.fromkeys(self.line(s) for s in steps))[:420]
                + (f'。用到的文件：{"、".join(Path(i).name for i in inputs)}。下次说「跑一下{name}」，换文件就说「用 新文件名 跑{name}」' if inputs else f'。下次说「跑一下{name}」')
                + (f'。注意：有 {len(typed)} 处数字是写进文字里的，换数据时能对上的会更新，对不上的会在文件里标出「{linking.MARK.strip("【】")}」，例如：{typed[0]}' if typed else ''))

    @staticmethod
    def _sources(step):
        args, out = step['args'], []
        if args.get('op') not in READS.get(step['verb'], ()):
            return out
        for key in SOURCES:
            if step['args'].get('op') == 'new' and key != 'template':
                continue
            value = args.get(key)
            out += [v for v in (value if isinstance(value, list) else [value]) if isinstance(v, str) and v.strip()]
        return out

    def _file(self, given, old):
        """The file that the user means by a name: a path, a file beside the old one, or a part of its name."""
        files = self.work.files
        given = re.sub(r'^(?:桌面|下载|文档)(?:上|里)?的', lambda m: m[0][:2] + '\\\\', str(given)).strip()
        bare = given.replace('文件', '').strip() or given
        for form in dict.fromkeys((given, bare)):
            for name in (form, form + Path(old).suffix):
                try:
                    return str(files.allowed(name, reading=True))
                except OfficeError as error:
                    if 'does not exist' not in str(error):
                        raise
        before = files.allowed(old)
        places = [p for p in (before.parent, *files.places.values()) if p.is_dir()]
        key = tables.fold(Path(bare).stem)
        for place in dict.fromkeys(places):
            fitting = [p for p in files.walk(place) if p.suffix.lower() == before.suffix.lower() and key and key in tables.fold(p.stem)]
            if len(fitting) == 1:
                return str(fitting[0])
            if fitting:
                raise OfficeError(f'「{given}」对得上几个文件：{"、".join(p.name for p in fitting[:6])}。说完整的名字')
        raise OfficeError(f'没有找到「{given}」')

    def op_run(self, args):
        name, flow = self._found(args)
        given, inputs = tables._as_list(args.get('files') or args.get('file') or args.get('path')), flow.get('inputs') or []
        if len(given) > len(inputs):
            raise OfficeError(f'流程「{name}」只用到 {len(inputs)} 个文件：{"、".join(Path(i).name for i in inputs)}')
        names, dates = {}, {}
        for new in given:  # to the old file whose name is most like it, else in their order
            left = [i for i in inputs if i not in names]
            shape = lambda text: _PERIOD.sub('#', Path(str(text)).stem)
            old = next((i for i in left if shape(i) == shape(new)), left[0])
            found = self._file(new, old)
            names[old] = found
            dates.update(moved_on(Path(old).stem, Path(found).stem))
            names.setdefault(Path(old).name, Path(found).name)
            names.setdefault(Path(old).stem, Path(found).stem)
        for one in inputs:
            if one not in names and not self.work.files.allowed(one).exists():
                raise OfficeError(f'流程用到的 {Path(one).name} 不在了。说「用 新文件名 跑{name}」')
        done, warned, files, notes, in_book, marked, sheets = [], [], [], [], False, 0, None
        self.running = True
        try:
            for n, step in enumerate(flow['steps'], 1):
                com.check()
                verb, old = step['verb'], step['args']
                now = renewed(old, dates, names)
                if verb == 'excel' and not in_book:
                    in_book = True
                    kind = Path(str(now.get('path') or now.get('file') or '')).suffix.lower()
                    if now.get('op') in ('import', 'invoices') or now.get('op') == 'open' and kind not in ('.xlsx', '.xlsm', '.xls', '.xlsb', '.ods'):
                        # such data become a sheet of the workbook in front, which may be the one of last month
                        self.work._one('excel', {'op': 'new'})
                        if now.get('op') != 'invoices':
                            now = {**now, 'again': True}
                left = typed_figures(verb, now)
                if verb == 'excel':
                    sheets = None
                elif verb in ('word', 'slides') and now.get('op') in ('new', 'add', 'replace') and (given or flow.get('sheets')):
                    sheets = linking.sheets_of(self.work.excel) if sheets is None else sheets
                    old_ones = flow.get('sheets') or {}
                    same = bool(old_ones) and not dates and all(sheets.get(names.get(k, k)) == v for k, v in old_ones.items())
                    fresh = linking.Fresh(old_ones, sheets, names, _PERIOD, same)
                    now, left = fresh.step(now), fresh.left + ([] if same else typed_figures(verb, {'op': 'replace', 'pairs': now.get('pairs')}))
                    marked += len(left)
                before = self.now()
                try:
                    told = self.work._one(verb, now)
                except OfficeError as error:
                    raise OfficeError(f'流程「{name}」停在第 {n} 步（共 {len(flow["steps"])} 步，{self.line({"verb": verb, "args": now})}）：{error}'
                                      + (f'。前面做好的：{"、".join(done)}' if done else '。还没有改动任何东西')) from None
                after = self.now()
                made = sorted(s for b, s in after['sheets'] - before['sheets'] if b.lower() == after['excel'].lower()) if old.get('op') != 'save' else []
                for was, is_ in zip(step.get('made') or (), made):  # a sheet that got another name this time
                    if was != is_:
                        names[was] = is_
                if step.get('after') and after.get(verb):
                    names[step['after']], names[Path(step['after']).name] = after[verb], Path(after[verb]).name
                notes += re.findall(r'NOTE: (.+)', told) + re.findall(r'Correct this now[^:]*: (.+)', told)
                if old.get('op') == 'invoices' and 'NOT certain' in told:
                    notes.append(told[told.index('Tell the user'):][:500])
                warned += left
                if now.get('op') in ('save', 'export') or now.get('path') and now.get('op') in ('new', 'fill'):
                    files += re.findall(r'(?:Saved(?: as)?|Exported(?: to)?|to) ((?:[A-Za-z]:\\)[^\n"<>|]+?\.\w{2,5})\b', told)
                done.append(self.line({'verb': verb, 'args': now}))
            wrong = ''
            if any(s['verb'] == 'excel' for s in flow['steps']) and self.work.excel.book:
                try:
                    wrong = self.work.excel.do({'op': 'check'})
                except OfficeError:
                    pass
        finally:
            self.running = False
        bad = '' if re.search(r'^(?:No |Nothing|0 |All)|no (?:formula )?(?:errors|problems)', wrong, re.I) or not wrong else wrong[:400]
        return (f'流程「{name}」做完了，{len(done)} 步'
                + (f'，把{"、".join(f"{a}换成了{b}" for a, b in list(dates.items())[:1])}' if dates else '')
                + (f'。文件：{"、".join(Path(f).name for f in dict.fromkeys(files))}' if files else '')
                + (f'。请核对这 {len(warned)} 处，它们是第一次手工写的，数字没有更新{f"，文件里标着{linking.MARK}" if marked else ""}：' + '；'.join(warned[:8]) if warned else '')
                + ('。检查发现：' + bad if bad else '') + ('\nNOTE: ' + ' | '.join(dict.fromkeys(notes))[:900] if notes else ''))
