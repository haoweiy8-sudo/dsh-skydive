"""Which names mean the same, and which entries of two accounts belong together. Only calculations, no Office.

What is certain and what is only likely is kept apart everywhere: a likely pair is shown to the user, never counted as settled.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass, field
import difflib
from functools import lru_cache
import math
import re

import tables

# -- names ----------------------------------------------------------------------------------------------
_REGIONS = ('北京 上海 天津 重庆 河北 山西 辽宁 吉林 黑龙江 江苏 浙江 安徽 福建 江西 山东 河南 湖北 湖南 广东 海南 四川 贵州 云南 陕西 甘肃 青海 '
            '台湾 内蒙古 广西 西藏 宁夏 新疆 香港 澳门 广州 深圳 珠海 佛山 东莞 中山 惠州 南京 苏州 无锡 常州 南通 徐州 杭州 宁波 温州 嘉兴 绍兴 金华 '
            '合肥 福州 厦门 泉州 南昌 济南 青岛 烟台 潍坊 郑州 洛阳 武汉 长沙 南宁 海口 成都 绵阳 贵阳 昆明 西安 兰州 西宁 银川 乌鲁木齐 '
            '石家庄 唐山 太原 沈阳 大连 长春 哈尔滨 呼和浩特 东京 大阪 东京都 大阪府 京都').split()
_REGION = re.compile('(?:' + '|'.join(sorted(_REGIONS, key=len, reverse=True)) + ')(?:特别行政区|自治区|省|市)?')
_FORMS = (('branch', r'(?:第?[一二三四五六七八九十\d]+)?(?:分公司|分店|分厂|分行|支行|办事处|营业部|门店)'),
          ('stock', r'股份(?:有限)?(?:公司)?|\(株\)|㈱|株式会社|\b(?:inc|corp(?:oration)?|plc|ag)\b\.?'),
          ('limited', r'有限责任公司|有限公司|\b(?:co\.?\s*,?\s*ltd|ltd|limited|llc|gmbh)\b\.?|有限会社|\(有\)'),
          ('group', r'集团(?:公司)?|\bgroup\b'),
          ('company', r'总公司|公司|\b(?:co|company)\b\.?'))
_FORM = re.compile('|'.join(f'(?P<{name}>{text})' for name, text in _FORMS), re.I)
_NUMERAL = str.maketrans('一二三四五六七八九', '123456789')
_COUNTED = re.compile(r'第[一二三四五六七八九十\d]+|[一二三四五六七八九十]+(?=[厂店号分部区期队组车校院库])')  # not the 三 of 张三
SURE, LIKELY = .95, .7


@dataclass(frozen=True)
class Name:
    whole: str
    core: str
    regions: frozenset
    forms: frozenset
    numbers: tuple


@lru_cache(maxsize=1 << 16)
def name_of(text):
    """A name taken apart: what is left without its place and its legal form, and these two."""
    plain = tables.half(str(text)).casefold()
    plain = plain.replace('（', '(').replace('）', ')')
    forms = frozenset(m.lastgroup for m in _FORM.finditer(plain))
    bare = _FORM.sub(' ', plain)
    regions = frozenset(re.sub(r'(?:特别行政区|自治区|省|市)$', '', m[0]) for m in _REGION.finditer(bare))
    rest = re.sub(r'[\W_]+', '', _REGION.sub('', bare))
    return Name(re.sub(r'[\W_]+', '', plain), rest or re.sub(r'[\W_]+', '', bare) or re.sub(r'[\W_]+', '', plain), regions, forms,
                tuple(sorted(re.findall(r'\d+', _COUNTED.sub(lambda m: m[0].translate(_NUMERAL), plain)))))


def _inside(short, long):
    """Whether the signs of the short word stand in the long one in the same order: 中石化 in 中国石油化工."""
    at = 0
    for sign in short:
        at = long.find(sign, at) + 1
        if not at:
            return False
    return True


def alike(a, b):
    """(0 to 1, what makes them different). From SURE on they are the same name; from LIKELY on somebody should look."""
    a, b = name_of(str(a)), name_of(str(b))
    if a.whole == b.whole:
        return (1., '') if a.whole else (0., '')
    if not a.core or not b.core or a.numbers != b.numbers:
        return .3, '编号或数字不同'
    if a.regions and b.regions and a.regions != b.regions:
        return .4, '地区不同'
    clash = [f for f in ('branch',) if (f in a.forms) != (f in b.forms)]
    if {'stock', 'limited', 'group'} & a.forms and {'stock', 'limited', 'group'} & b.forms and (
            a.forms - {'company'} != b.forms - {'company'}):
        clash.append('form')
    if a.core == b.core:
        if clash:
            return .85, '分公司与总公司' if 'branch' in clash else '公司形式不同'
        return (.9, '只有一边写了地区') if a.regions != b.regions else (.97, '只差括号、空格或公司后缀')
    short, long = sorted((a.core, b.core), key=len)
    if len(short) >= 2 and short in long:
        return max(.72, .72 + .15 * len(short) / len(long)), '一边像是简称'
    if len(short) >= 2 and len(short) <= 4 and re.search(r'[\u4e00-\u9fff]', short) and long[0] == short[0] and _inside(short, long):
        return .71, '一边像是简称'
    score = difflib.SequenceMatcher(None, a.core, b.core, False).ratio()
    if len(short) >= 4 and len(short) == len(long) and sum(x != y for x, y in zip(short, long)) == 1:
        return max(.8, min(.88, score)), '只差一个字'
    return min(.88, score), '写法相近' if score >= LIKELY else '不同'


class Names:
    """Many names that others are looked up in, without comparing each with each."""

    def __init__(self, names):
        self.names = list(dict.fromkeys(str(n) for n in names if not tables.blank(n)))
        self.parts, self.whole = defaultdict(set), {}
        for i, text in enumerate(self.names):
            name = name_of(text)
            self.whole.setdefault(name.whole, i)
            for part in self._parts(name.core):
                self.parts[part].add(i)

    @staticmethod
    def _parts(core):
        return {core[i:i + 2] for i in range(len(core) - 1)} | set(core[:1]) | {core}

    def near(self, text, most=3, least=LIKELY, itself=True):
        """[(score, name, why)], the best first. An equal name is the only answer, unless `itself` is false."""
        name = name_of(str(text))
        if itself and name.whole in self.whole:
            return [(1., self.names[self.whole[name.whole]], '')]
        count = Counter()
        for part in self._parts(name.core):
            there = self.parts.get(part, ())
            if len(there) <= 4000:
                count.update(dict.fromkeys(there, 3 if len(part) > 1 else 1))
        found = [(*alike(text, self.names[i]), self.names[i]) for i, _ in count.most_common(40)]
        return sorted(((score, other, why) for score, why, other in found if score >= least), reverse=True)[:most]


def pairs(left, right):
    """For every name on the left its partner on the right: [(name, partner or '', score, verdict, why)]."""
    there, out = Names(right), []
    for text in dict.fromkeys(str(n) for n in left if not tables.blank(n)):
        near = there.near(text)
        if not near:
            out.append((text, '', None, '没有找到', ''))
            continue
        score, other, why = near[0]
        double = [o for s, o, _ in near[1:] if s >= SURE]
        if score == 1:
            out.append((text, other, 1., '相同', ''))
        elif score >= SURE and not double:
            out.append((text, other, score, '同一家', why))
        else:
            others = '、'.join(o for _, o, _ in near[1:])
            out.append((text, other, score, '请核对', why + (f'；也可能是 {others}' if others else '')))
    return out


def families(names):
    """Names of one column that may mean the same: [(members with their counts, verdict, why)], the largest first."""
    count = Counter(str(n).strip() for n in names if not tables.blank(n))
    listed, parent, why, sure = list(count), {}, {}, {}

    def root(n):
        while parent.get(n, n) != n:
            n = parent[n]
        return n
    there = Names(listed)
    for text in listed:
        for score, other, reason in there.near(text, most=6, itself=False):
            if other == text:
                continue
            a, b = root(text), root(other)
            if a != b:
                parent[b] = a
                why[a] = [*why.get(a, []), *why.get(b, []), reason or '只差大小写或空格']
                sure[a] = sure.get(a, True) and sure.get(b, True) and score >= SURE
    # names that differ only in case, width or spaces are the same key in `whole`
    for text in listed:
        first = there.names[there.whole[name_of(text).whole]]
        if first != text and root(first) != root(text):
            a, b = root(first), root(text)
            parent[b] = a
            why[a] = [*why.get(a, []), *why.get(b, []), '只差大小写、空格或标点']
            sure[a] = sure.get(a, True) and sure.get(b, True)
    group = defaultdict(list)
    for text in listed:
        group[root(text)].append(text)
    return sorted(((sorted(((m, count[m]) for m in members), key=lambda i: -i[1]), '同一家' if sure[a] else '请核对',
                    '、'.join(dict.fromkeys(why[a]))) for a, members in group.items() if len(members) > 1),
                  key=lambda g: -sum(n for _, n in g[0]))


# -- entries of two accounts ----------------------------------------------------------------------------
@dataclass
class Entry:
    row: int  # its place in the table
    cents: int
    day: object = None
    name: str = ''
    key: str = ''


@dataclass
class Group:
    state: str  # one of STATES
    how: str
    left: list
    right: list
    why: list = field(default_factory=list)

    def difference(self, left, right):
        return sum(left[i].cents for i in self.left) - sum(right[i].cents for i in self.right)


AGREED, DIFFERENT, DOUBT, ONLY_LEFT, ONLY_RIGHT = '一致', '金额不符', '请核对', '只在左边', '只在右边'
STATES = (AGREED, DIFFERENT, DOUBT, ONLY_LEFT, ONLY_RIGHT)
MOST_PARTS, MOST_CANDIDATES = 8, 26


def opposite(left, right):
    """Whether one side books with the other sign, as a bank and its customer do."""
    a, b = Counter(e.cents for e in left), Counter(e.cents for e in right)
    same = sum((a & b).values())
    turned = sum((a & Counter({-k: v for k, v in b.items()})).values())
    return turned > 2 * same and turned >= 3


def _apart(a, b):
    return 0 if a.day is None or b.day is None else abs(math.floor(a.day) - math.floor(b.day))


class Reconciler:
    def __init__(self, left, right, days=3, within=0, many=True, check=lambda: None):
        self.left, self.right, self.days, self.within, self.many, self.check = left, right, days, within, many, check
        self.free = [set(range(len(left))), set(range(len(right)))]
        self.groups = []
        self.named = any(e.name for e in left) and any(e.name for e in right)
        self.known = {}

    def likeness(self, a, b):
        """How far two names fit, or None when one of them is missing."""
        if not a.name or not b.name:
            return None
        if (a.name, b.name) not in self.known:
            self.known[a.name, b.name] = alike(a.name, b.name)[0]
        return self.known[a.name, b.name]

    def take(self, state, how, left, right, *why):
        self.free[0] -= set(left)
        self.free[1] -= set(right)
        self.groups.append(Group(state, how, sorted(left), sorted(right), [w for w in why if w]))

    def run(self):
        self.by_key()
        self.one_to_one()
        if self.many:
            self.one_to_many(0)
            self.one_to_many(1)
        self.taken_back()
        for side, state in ((0, ONLY_LEFT), (1, ONLY_RIGHT)):
            for i in sorted(self.free[side]):
                entry = (self.left, self.right)[side][i]
                self.groups.append(Group(state, '', [i] if side == 0 else [], [i] if side else [],
                                         [f'另一边没有编号 {entry.key}'] if entry.key else []))
        return self.groups

    def by_key(self):
        sides = []
        for entries in (self.left, self.right):
            found = defaultdict(list)
            for i, e in enumerate(entries):
                if e.key:
                    found[e.key].append(i)
            sides.append(found)
        for key in sides[0]:
            if key in sides[1]:
                left, right = sides[0][key], sides[1][key]
                off = sum(self.left[i].cents for i in left) - sum(self.right[i].cents for i in right)
                late = max((_apart(self.left[i], self.right[k]) for i in left for k in right), default=0)
                self.take(AGREED if abs(off) <= self.within else DIFFERENT, '按编号', left, right,
                          f'日期相差 {late} 天' if late > self.days else '',
                          f'编号出现 {len(left)} 对 {len(right)} 次' if len(left) + len(right) > 2 else '')

    def cost(self, a, b):
        """Smaller fits better: the days between them, and names that differ."""
        like = self.likeness(a, b)
        return _apart(a, b) + (0 if like is None or like >= SURE else .5 if like >= LIKELY else self.days + 1)

    def one_to_one(self):
        amounts = sorted((self.right[k].cents, k) for k in self.free[1])
        values = [c for c, _ in amounts]
        import bisect
        near = {}
        for i in self.free[0]:
            a = self.left[i]
            low, high = bisect.bisect_left(values, a.cents - self.within), bisect.bisect_right(values, a.cents + self.within)
            near[i] = sorted((self.cost(a, self.right[k]), abs(a.cents - self.right[k].cents), k) for _, k in amounts[low:high]
                             if _apart(a, self.right[k]) <= self.days)
        self.check()
        mine, theirs = {}, {}
        for cost, off, i, k in sorted((c, o, i, k) for i, listed in near.items() for c, o, k in listed):
            if i not in mine and k not in theirs:
                mine[i], theirs[k] = k, i

        def place(start):
            """Let other entries step aside when that settles one more."""
            waits, came = [start], {}  # came: right entry -> the left one that wants it
            for i in waits:
                for _, _, k in near[i]:
                    if k in came:
                        continue
                    came[k] = i
                    if k in theirs:
                        waits.append(theirs[k])
                        continue
                    while True:
                        i = came[k]
                        before = mine.get(i)
                        mine[i], theirs[k] = k, i
                        if before is None:
                            return
                        k = before
        for i in sorted(near, key=lambda i: (len(near[i]), i)):
            if i not in mine and near[i] and len(near[i]) < 200:
                place(i)
        waiting = defaultdict(list)  # left entries without a partner, by the right ones that would have fitted
        for i, listed in near.items():
            if i not in mine:
                for cost, _, k in listed:
                    waiting[k].append((cost, i))
        for i, k in sorted(mine.items()):
            a, b = self.left[i], self.right[k]
            cost, like = self.cost(a, b), self.likeness(a, b)
            rivals = (sum(c <= cost for c, _ in waiting[k])
                      + sum(c <= cost and other not in theirs for c, _, other in near[i]))
            doubt = [f'还有 {rivals} 笔金额和日期同样吻合' if rivals else '',
                     f'名称不同：{a.name} / {b.name}' if like is not None and like < LIKELY else '',
                     f'编号不同：{a.key} / {b.key}' if a.key and b.key else '']
            self.take(DOUBT if any(doubt) else AGREED, '金额和日期' if a.day is not None and b.day is not None else '金额',
                      [i], [k], *doubt, f'日期相差 {_apart(a, b)} 天' if _apart(a, b) else '')

    def one_to_many(self, side):
        """One entry that the other side has booked in several parts."""
        whole, parts = ((self.left, self.right), (self.right, self.left))[side]
        for i in sorted(self.free[side], key=lambda i: -abs(whole[i].cents)):
            self.check()
            a = whole[i]
            if not a.cents:
                continue
            listed = [k for k in self.free[1 - side]
                      if parts[k].cents and (parts[k].cents > 0) == (a.cents > 0)
                      and abs(parts[k].cents) <= abs(a.cents) + self.within and _apart(a, parts[k]) <= self.days
                      and ((like := self.likeness(a, parts[k])) is None or like >= LIKELY)]
            if len(listed) < 2:
                continue
            listed.sort(key=lambda k: (_apart(a, parts[k]), -abs(parts[k].cents)))
            cut, listed = len(listed) > MOST_CANDIDATES, listed[:MOST_CANDIDATES]
            found = self.subsets([abs(parts[k].cents) for k in listed], abs(a.cents))
            if not found:
                continue
            best = min(found, key=lambda s: (max(_apart(a, parts[listed[n]]) for n in s), len(s)))
            tries = sum(math.comb(len(listed), n) for n in range(2, min(MOST_PARTS, len(listed)) + 1))
            chance = tries * (2 * self.within + 1) / max(1, sum(abs(parts[k].cents) for k in listed))
            picked = [listed[n] for n in best]
            doubt = [f'有 {len(found)}{"" if len(found) < 5 else " 种以上"}种拆法' if len(found) > 1 else '',
                     '候选太多，也可能只是凑巧相等' if chance > .05 and len(picked) < len(listed) or cut else '']
            late = max(_apart(a, parts[k]) for k in picked)
            left, right = ([i], picked) if side == 0 else (picked, [i])
            self.take(DOUBT if any(doubt) else AGREED, f'一笔对 {len(picked)} 笔', left, right, *doubt,
                      f'日期最多相差 {late} 天' if late else '')

    def subsets(self, sizes, goal, most=5):
        """Up to `most` ways to reach the goal with 2 to MOST_PARTS of the sizes."""
        order = sorted(range(len(sizes)), key=lambda n: -sizes[n])
        rest = [0] * (len(order) + 1)
        for at in range(len(order) - 1, -1, -1):
            rest[at] = rest[at + 1] + sizes[order[at]]
        out, budget = [], [120_000]

        def go(at, left, picked):
            budget[0] -= 1
            if budget[0] < 0 or len(out) >= most:
                return
            if abs(left) <= self.within and len(picked) >= 2:
                out.append(list(picked))
                return
            if at == len(order) or len(picked) == MOST_PARTS or rest[at] < left - self.within or left < -self.within:
                return
            if sizes[order[at]] <= left + self.within:
                picked.append(order[at])
                go(at + 1, left - sizes[order[at]], picked)
                picked.pop()
            go(at + 1, left, picked)
        go(0, goal, [])
        return out

    def taken_back(self):
        """Two entries of one side that cancel each other out: a booking and its reversal."""
        for side, entries in enumerate((self.left, self.right)):
            there = defaultdict(list)
            for i in sorted(self.free[side]):
                there[entries[i].cents].append(i)
            for i in sorted(self.free[side]):
                a = entries[i]
                if a.cents <= 0 or i not in self.free[side]:
                    continue
                back = next((k for k in there.get(-a.cents, ()) if k in self.free[side] and _apart(a, entries[k]) <= 31
                             and ((like := self.likeness(a, entries[k])) is None or like >= LIKELY)), None)
                if back is not None:
                    self.take(DOUBT, '同一边冲销', [i, back] if side == 0 else [], [i, back] if side else [],
                              '一正一负互相抵消，另一边都没有')
