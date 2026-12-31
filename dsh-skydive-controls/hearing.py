"""Put right what the local speech model misheard: names of programs and sites, and words that sound the same.

The model writes "onen" for OneNote and "gHub" for GitHub. A heard name is compared by its sound with the
names that may be meant: well-known products, the programs in the user's taskbar and their own flows. Where
a program is expected ("打开…", "用…") a rougher likeness is enough than elsewhere. Text that the user
dictates, file names and searches for other words stay as they were heard.
"""
import ctypes
from functools import lru_cache
import re

# What is written, and how it may sound to the speech model when it is spoken within a Chinese sentence.
NAMES = {
    'Excel': ('exel', 'ikesaier'), 'Word': (), 'PowerPoint': ('powerpointin', 'powerpo'), 'PPT': (), 'PDF': ('pf', 'ddf'), 'Outlook': ('oplook', 'daolook'), 'OneNote': ('onenot', 'onen', 'wannote'),
    'OneDrive': ('onedrve',), 'Teams': ('tams',), 'Edge': ('adch', 'aiqi'), 'Chrome': ('crome', 'cme'), 'Firefox': (), 'Safari': (), 'Bing': (), 'Google': (), 'Gemini': (), 'Copilot': (),
    'GitHub': ('dithub', 'thub', 'ghub', 'gthub', 'dihub'), 'GitLab': (), 'YouTube': ('newtube',), 'Bilibili': (), 'Twitter': (), 'Facebook': (), 'Instagram': (), 'TikTok': (), 'WhatsApp': (), 'Telegram': (),
    'Zoom': ('zum', 'som'), 'Skype': (), 'Slack': (), 'Discord': (), 'Steam': ('streamam',), 'Spotify': (), 'Netflix': (), 'Notion': ('noshen', 'nion', 'nosheng', 'noshe'), 'Obsidian': (), 'Figma': (), 'Canva': (),
    'Photoshop': (), 'Illustrator': (), 'Premiere': (), 'Lightroom': (), 'Acrobat': (), 'Blender': (), 'AutoCAD': (), 'MATLAB': (), 'Visual Studio Code': ('visualtcode', 'vissualtudcode', 'visualtiocode'),
    'Visual Studio': (), 'VS Code': ('vscoat', 'bscode'), 'Python': ('pyyython', 'pthon'), 'Java': (), 'JavaScript': (), 'Docker': (), 'PowerShell': (), 'Windows': (), 'Power BI': (), 'Access': (), 'Visio': (),
    'DeepSeek': ('deepse', 'deeps'), 'ChatGPT': ('chagpt', 'checkgpt', 'chackgpt', 'chckgpt'), 'Claude': ('claud',), 'OpenAI': (), 'DSH Skydive': ('dshkyd', 'tshskyd', 'dshskyd', 'dshdive', 'dshskyline'),
    'DSH NEXT': (), 'Amazon': (), 'Wikipedia': (), 'WPS': (), 'QQ': (), 'CSV': (), 'WeChat': (),
}
HAN = ('微信', '记事本', '计算器', '画图', '浏览器', '资源管理器', '任务管理器', '控制面板', '设置', '回收站', '百度', '淘宝', '京东', '知乎', '微博', '哔哩哔哩', '钉钉', '飞书', '腾讯会议', '网易云音乐', '剪映', '豆包')
# English words that are no names, though they may resemble one. They stay unless a program is expected there.
WORDS = frozenset('a an the and or of to in on at up it is my new old note notes team stream streams sky dive hub git tube power point look out one drive sheet sheets work world words book books '
                  'check chat code studio visual class cell sales total date name list report data test demo home page file files folder window access total price email mail edge case bin king thing zoo room '
                  'room rooms soon son some sum same time times safe fire fox box'.split())
_SLOT = re.compile(r'(?:打开|启动|关闭|关掉|切换到|切到|回到|进入|安装|下载|卸载|登录|登陆|导入|导入到|导出到|放到|复制到|粘贴到|转成|转换成|转为|导出成|保存成|存成|另存为|最新版的|\b(?:open|launch|start|close|switch to|go to|into|in|with|using))\s*(?:一下|我的|the|my)?\s*$', re.I)
_WITH = re.compile(r'(?:^|[，,。\s]|帮我|请|然后|再)(?:用|在|从|拿)\s*$')
_SEARCH = re.compile(r'(?:搜索|搜一下|搜|查找|查一下|查|找|search(?: for)?|find)\s*$', re.I)
# From these words on the user dictates content, so nothing there is touched.
_DICTATED = re.compile(r'输入|键入|写上|写着|填写|填上|填入|内容[是为：:]|标题[是为：:]|叫做?|命名为|改名[为成]|名字[是为]|翻译一下|\b(?:type|write|enter|named|called)\b', re.I)
_RUN = re.compile(r'[A-Za-z](?:[A-Za-z0-9+#]| (?=[A-Za-z]))*')
_FILE = re.compile(r'^\.[A-Za-z0-9]{1,5}\b|^[\\/:@_\d-]')
_EDGE = r'a|h|it|at|ad|ch|ach|adch|age|match|mattch'  # what is left of the short word Edge between Chinese words
_VOWELS = frozenset('aeiouy')
_NEAR = {frozenset(p) for p in ('ck', 'kq', 'cs', 'sz', 'dt', 'bp', 'vw', 'vf', 'gj', 'jd', 'gk', 'mn', 'lr', 'xs', 'gd', 'fh', 'xk')}


@lru_cache(maxsize=1)
def _reader():
    """The converter from Chinese characters to pinyin that is part of Windows, or None."""
    try:
        icu, error = ctypes.WinDLL('icu.dll'), ctypes.c_int(0)
        icu.utrans_openU.restype = ctypes.c_void_p
        made = icu.utrans_openU(ctypes.c_wchar_p('Han-Latin; Latin-ASCII; Lower'), -1, 0, None, 0, None, ctypes.byref(error))
        if not made or error.value > 0:
            return None
        call = icu.utrans_transUChars
        call.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p]
        return lambda text: _converted(call, made, text)
    except (OSError, AttributeError):
        return None


def _converted(call, made, text):
    size = len(text) * 8 + 16
    room, length, limit, error = ctypes.create_unicode_buffer(text, size), ctypes.c_int(-1), ctypes.c_int(len(text)), ctypes.c_int(0)
    call(made, room, ctypes.byref(length), size, 0, ctypes.byref(limit), ctypes.byref(error))
    return room.value if error.value <= 0 else text


@lru_cache(maxsize=4096)
def syllable(sign):
    """The sound of one Chinese character without its tone; anything else is its own sound."""
    reader = _reader()
    return reader(sign).strip() if reader and '\u4e00' <= sign <= '\u9fff' else sign.lower()


def sounds(text):
    return tuple(syllable(sign) for sign in text)


@lru_cache(maxsize=4096)
def _key(text):
    """The letters of a sound: no spaces, no doubled letters, one spelling for one sound."""
    text = re.sub(r'[^a-z0-9]', '', ''.join(syllable(sign) for sign in text))
    for old, new in (('ph', 'f'), ('ck', 'k'), ('sch', 'sh'), ('th', 't')):
        text = text.replace(old, new)
    return re.sub(r'(.)\1+', r'\1', text)


@lru_cache(maxsize=16384)
def likeness(a, b):
    """From 0 to 1, how alike two sounds are. Vowels count for less than consonants."""
    def cost(sign):
        return .6 if sign in _VOWELS else 1

    def change(x, y):
        return 0 if x == y else .35 if x in _VOWELS and y in _VOWELS else .5 if frozenset((x, y)) in _NEAR else 1.1
    row = [0.0]
    for sign in b:
        row.append(row[-1] + cost(sign))
    whole = row[-1]
    for x in a:
        last, row = row, [row[0] + cost(x)]
        for n, y in enumerate(b):
            row.append(min(last[n + 1] + cost(x), row[n] + cost(y), last[n] + change(x, y)))
    return max(0.0, 1 - row[-1] / max(whole, sum(map(cost, a)), .1))


class Names:
    """The names that may be meant now: the known ones, and those of the user's programs and flows."""

    def __init__(self, own=(), flows=()):
        self.latin, self.han, self.flows = {}, {}, {}
        for name, heard in NAMES.items():
            for sound in (name, *heard):
                self.latin.setdefault(_key(sound), name)
        self.exact = {re.sub(r'\W', '', n).lower(): n for n in NAMES}
        for name in own:
            if re.fullmatch(r"[A-Za-z][\w .+#'-]{1,40}", name):
                self.latin.setdefault(_key(name), name)
                self.exact.setdefault(re.sub(r'\W', '', name).lower(), name)
        for name in (*HAN, *own):
            if re.fullmatch(r'[\u4e00-\u9fff]{2,12}', name):
                self.han.setdefault(sounds(name), name)
        for name in flows:
            if re.fullmatch(r'[\u4e00-\u9fff]{2,20}', name):
                self.flows.setdefault(sounds(name), name)

    def nearest(self, heard, least):
        """The one name that sounds like this, or None if none or two of them do."""
        key, scores = _key(heard), {}
        if len(key) < 2:
            return None
        if key in self.latin:
            return self.latin[key], 1.0
        if len(key) < 4:
            return None  # too little was heard to guess from
        for sound, name in self.latin.items():
            if len(sound) < 3 or not .6 < len(key) / len(sound) < 1.7:
                continue
            scores[name] = max(scores.get(name, 0), likeness(key, sound))
        best = sorted(scores.items(), key=lambda pair: -pair[1])[:2]
        if not best or best[0][1] < least or len(best) > 1 and best[0][1] - best[1][1] < .1:
            return None
        return best[0]


@lru_cache(maxsize=8)
def names(own=(), flows=()):
    return Names(own, flows)


def _latin(text, known):
    """Correct the names in Latin letters, from the back so that the places stay right."""
    for match in reversed(list(_RUN.finditer(text))):
        start, end = match.span()
        run, before, after = match[0].rstrip(), text[:start], text[match.start() + len(match[0].rstrip()):]
        end = start + len(run)
        if _FILE.match(after) or before[-1:] in ('.', '\\', '/', ':', '@', '_', '"', '“', '「', '《'):
            continue
        plain = re.sub(r'\W', '', run).lower()
        if plain in known.exact:
            text = text[:start] + known.exact[plain] + text[end:]
            continue
        if re.search(r'打开\s*$', before) and re.match(r'\s*浏览器', after) and re.fullmatch(_EDGE, plain):
            text = f'{before}Edge{after}'
            continue
        expected, using = bool(_SLOT.search(before)), bool(_WITH.search(before))
        if using and re.match(r'\s*(?:浏览器)?(?:打开|搜索|访问|上网)', after) and re.fullmatch(_EDGE, plain):
            text = f'{before}Edge{after}'  # one short syllable, of which the model catches only a part
            continue
        if (run.isupper() and len(run) <= 5 or run.lower() in WORDS) and not (expected and run.lower() in ('stream', 'streams')):
            continue
        if ' ' in run and not expected and not using and not re.search(r'[\u4e00-\u9fff]', text):
            continue  # an English sentence, not a name
        least = .84 if _SEARCH.search(before) else .62 if expected or using else .76
        found, taken = known.nearest(run, least), 0
        if expected or using:
            # the model may write the end of a name as a Chinese character: "no升" for Notion
            tail = re.match(r'[\u4e00-\u9fff]', after)
            longer = tail and len(plain) <= 4 and known.latin.get(_key(run + tail[0]))
            if longer and (found is None or found[1] < 1):
                found, taken = (longer, 1.0), 1
        if found:
            text = before + found[0] + after[taken:]
    return text


def _split_words(text, known):
    """"打开到look": a Chinese character at the front of a name that belongs to it."""
    def whole(match):
        name = known.latin.get(_key(match[2] + match[3]))
        return match[1] + name if name else match[0]
    return re.sub(r'(打开|启动|切换到)([\u4e00-\u9fff])([A-Za-z]{2,})', whole, text)


_NAMED = re.compile(r'(打开|启动|关闭|关掉|切换到|切到|回到|进入|(?:^|[，,。])在|(?:^|[，,。])用)(?:一下)?(?=[\u4e00-\u9fff]{2})')
_RUNS = re.compile(r'^(?:请|帮我)?([\u4e00-\u9fff])一(下|遍|次)(?=[\u4e00-\u9fff]{2})')


def _same_sound(text, table, start, ending=False):
    """Replace what follows from here by the longest name that sounds exactly like it."""
    rest = re.match(r'[\u4e00-\u9fff]+', text[start:])
    heard = sounds(rest[0]) if rest else ()
    for size in range(len(heard), 1, -1):
        name = table.get(heard[:size])
        if name and not (ending and size != len(heard)):
            return text[:start] + name + text[start + size:], True
    return text, False


_FIXES = [(re.compile(old), new) for old, new in (
    (r'[解姐接](?=一[份篇封][\u4e00-\u9fff])', '写'),
    (r'(文件夹|工作簿|工作表|文档|文件|幻灯片)教(?=[\u4e00-\u9fffA-Za-z0-9])', r'\1叫'),
    (r'((?:滚动?|翻|[上下]翻|往[上下]滚动?)一)[夜业]', r'\1页'),
)]


def corrected(text, own=(), flows=()):
    """The sentence as it was probably said. What sounds like nothing known stays as it is."""
    if not text or len(text) > 400:
        return text
    known = names(tuple(own), tuple(flows))
    for wrong, right in _FIXES:
        text = wrong.sub(right, text)
    dictated = _DICTATED.search(text)
    head, tail = (text[:dictated.start()], text[dictated.start():]) if dictated else (text, '')
    head = _latin(_split_words(head, known), known)
    for match in reversed(list(_NAMED.finditer(head))):
        head, _ = _same_sound(head, known.han, match.end())
    said = _RUNS.match(head)
    if said and known.flows and said[1] in '跑好讨考炮泡抛运放':
        head, found = _same_sound(head, known.flows, said.end(), ending=True)
        if found:
            head = f'{head[:said.start(1)]}跑{head[said.end(1):]}'
    return head + tail


_KANA = re.compile(r'[\u3040-\u30ff]')
_ORDER = re.compile(r'^(?:请|帮我|麻烦)?(?:打开|关闭|关掉|启动|切换|把|用|在|从|往|向|搜索|查|找|点击|点|按|新建|创建|做|画|写|删除|保存|复制|粘贴|下载|统计|整理|回复|停|取消|继续)')


def foreign(text):
    """Whether the model wrote a language that a user of a Chinese PC hardly spoke: kana, or English that is no request."""
    if _KANA.search(text):
        return True
    han = len(re.findall(r'[\u4e00-\u9fff]', text))
    letters = len(re.findall(r'[A-Za-z]', text))
    return letters > 6 and han < 3 and not re.match(r'\s*(?:please\s+)?(?:open|close|launch|start|stop|search|find|go|click|type|write|make|create|save|copy|paste|delete|show|scroll|play|send|reply|switch|run|use|'
                                                    r'what|how|can|could|turn|set|move|sort|add|put|download|select|press|undo|yes|no|ok|okay|continue|cancel)\b', text, re.I)


def better(first, second):
    """The second reading, as Chinese, is taken only if it is clearly a request; a Japanese or English user keeps the first."""
    han = len(re.findall(r'[\u4e00-\u9fff]', second))
    return second if han >= 3 and _ORDER.match(second.strip()) and not _KANA.search(second) else first
