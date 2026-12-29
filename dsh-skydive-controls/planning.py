"""What comes next, what differs from the plan, what made a figure change and which rows look wrong. Only calculations, no Office.

Every result carries its own proof: a forecast is tried on periods that are already known, the parts of a change add up to it.
"""
from collections import Counter, defaultdict
import math
import re
import statistics

import tables
from tables import DataError, blank, is_number, to_number

# -- forecast -------------------------------------------------------------------------------------------
METHOD_NAMES = {'last': '沿用最近一期', 'mean': '最近三期平均', 'trend': '直线趋势', 'holt': '逐期修正的趋势', 'season': '去年同期加增幅',
                'trend_season': '趋势乘季节系数'}


def _line(values):
    """(start, step) of the straight line that fits best."""
    n = len(values)
    mean_x, mean_y = (n - 1) / 2, math.fsum(values) / n
    under = math.fsum((x - mean_x) ** 2 for x in range(n))
    step = math.fsum((x - mean_x) * (y - mean_y) for x, y in enumerate(values)) / under if under else 0
    return mean_y - step * mean_x, step


def _holt(values, ahead):
    best = None
    for a in (.2, .4, .6, .8):
        for b in (.1, .3, .5):
            level, trend, wrong = values[0], values[1] - values[0], 0
            for y in values[1:]:
                wrong += abs(level + trend - y)
                before, level = level, a * y + (1 - a) * (level + trend)
                trend = b * (level - before) + (1 - b) * trend
            if best is None or wrong < best[0]:
                best = wrong, level, trend
    _, level, trend = best
    out, step = [], 1
    for _ in range(ahead):  # the trend fades, so that a few good months do not grow into the sky
        level += trend * step
        step *= .9
        out.append(level)
    return out


def predict(values, ahead, season, method):
    """The next `ahead` values, or None when there is too little for this method."""
    n = len(values)
    if method == 'last':
        return [values[-1]] * ahead
    if method == 'mean':
        return [math.fsum(values[-3:]) / 3] * ahead if n >= 3 else None
    if method == 'trend':
        start, step = _line(values)
        return [start + step * (n + k) for k in range(ahead)] if n >= 4 else None
    if method == 'holt':
        return _holt(values, ahead) if n >= 5 else None
    if not season or n < season + (3 if method == 'season' else season):
        return None
    if method == 'season':
        most = min(season, n - season)
        now, then = math.fsum(values[-most:]), math.fsum(values[-most - season:n - season])
        if then <= 0 or now <= 0:
            return None
        rate, out = now / then, list(values)
        for _ in range(ahead):
            out.append(out[-season] * rate)
        return out[n:]
    if min(values) <= 0:
        return None
    start, step = _line(values)
    base = [start + step * k for k in range(n + ahead)]
    if min(base) <= 0:
        return None
    for _ in range(2):  # the season bends the line, so take it out and fit again
        ratios = defaultdict(list)
        for k in range(n):
            ratios[k % season].append(values[k] / base[k])
        factor = [statistics.fmean(ratios[k]) for k in range(season)]
        mean = statistics.fmean(factor)
        factor = [f / mean for f in factor]
        start, step = _line([v / factor[k % season] for k, v in enumerate(values)])
        base = [start + step * k for k in range(n + ahead)]
        if min(base) <= 0:
            return None
    return [base[n + k] * factor[(n + k) % season] for k in range(ahead)]


def forecast(values, ahead, season=0):
    """{method, values, low, high, error, tried, scores}. The method is the one that was closest on the last known periods."""
    if len(values) < 4:
        raise DataError(f'Only {len(values)} complete periods. A forecast needs at least 4; say so instead of guessing')
    tests = min(max(3, min(ahead, 6)), len(values) // 3) or 1
    wrong = defaultdict(list)
    for cut in range(len(values) - tests, len(values)):
        for method in METHOD_NAMES:
            made = predict(values[:cut], min(ahead, len(values) - cut), season, method)
            if made is not None:
                wrong[method] += [(k, abs(p - values[cut + k])) for k, p in enumerate(made)]
    full = max(map(len, wrong.values()))
    scores = {m: math.fsum(e for _, e in w) / len(w) for m, w in wrong.items() if len(w) == full}
    plain = min((scores[m], m) for m in ('last', 'mean') if m in scores)
    best = min((s, list(METHOD_NAMES).index(m), m) for m, s in scores.items())
    # something clever has to be clearly better than something plain
    method = best[2] if best[0] < .95 * plain[0] else plain[1]
    if (made := predict(values, ahead, season, method)) is None:
        method, made = plain[1], predict(values, ahead, season, plain[1])
    if min(values) >= 0:
        made = [max(0, v) for v in made]
    # about 8 of 10 cases, from the mean error; wider than for errors that were not used to choose the method
    spread = 1.28 * 1.25 * 1.3 * scores[method]
    reach = [spread * math.sqrt(1 + k / 2) for k in range(ahead)]
    low = [v - r for v, r in zip(made, reach)]
    size = statistics.fmean(abs(v) for v in values[-tests:])
    return {'method': method, 'values': made, 'low': [max(0, v) for v in low] if min(values) >= 0 else low,
            'high': [v + r for v, r in zip(made, reach)], 'error': scores[method] / size if size else None, 'tried': tests,
            'scores': scores}


SEASONS = {'month': 12, 'quarter': 4, 'day': 7, 'week': 52, 'year': 0}


# -- plan and actual ------------------------------------------------------------------------------------
COSTS = re.compile(r'费|成本|支出|花费|开支|损耗|退货|投诉|不良|税|cost|expense|spend', re.I)
INCOME = re.compile(r'收入|销售|营收|利润|毛利|回款|产量|revenue|sales|income|profit', re.I)


def judge(plan, actual, less, limit):
    """What a difference means: more income is good, more cost is not."""
    if plan is None and actual is None:
        return ''
    if not plan:
        return '没有预算' if actual else ''
    if not actual:
        return '没有发生'
    rate = actual / plan - 1 if plan > 0 else None
    if rate is None:
        return '预算为负，请看差额'
    if abs(rate) <= limit:
        return '正常'
    return (f'超支 {rate:.1%}' if rate > 0 else f'节约 {-rate:.1%}') if less else (f'超额 {rate:.1%}' if rate > 0 else f'未达成 {-rate:.1%}')


# -- what made a figure change --------------------------------------------------------------------------
def parts_of_change(before, after):
    """[(item, before, after, change, share of the whole change)], the largest first. `before` and `after`: {item: value}."""
    whole = math.fsum(after.values()) - math.fsum(before.values())
    out = [(k, before.get(k, 0), after.get(k, 0), after.get(k, 0) - before.get(k, 0)) for k in {**before, **after}]
    return [(*line, line[3] / whole if abs(whole) > 1e-9 else None) for line in sorted(out, key=lambda i: (-abs(i[3]), str(i[0])))]


def price_and_volume(before, after):
    """How much of a change of a value comes from quantity, prices and the mix. Both are {item: (quantity, value)}."""
    both = [k for k in before if k in after and before[k][0] and after[k][0]]
    new = math.fsum(v for k, (_, v) in after.items() if k not in both)
    gone = -math.fsum(v for k, (_, v) in before.items() if k not in both)
    q0, q1 = math.fsum(before[k][0] for k in both), math.fsum(after[k][0] for k in both)
    v0 = math.fsum(before[k][1] for k in both)
    price = math.fsum(after[k][1] - before[k][1] / before[k][0] * after[k][0] for k in both)
    volume = v0 * (q1 / q0 - 1) if q0 else 0
    mix = math.fsum(before[k][1] / before[k][0] * (after[k][0] - before[k][0] * q1 / q0) for k in both) if q0 else 0
    out = {'数量变化': volume, '价格变化': price, '结构变化（贵的和便宜的占比变了）': mix, '新增项目': new, '不再有的项目': gone}
    whole = math.fsum(v for _, v in after.values()) - math.fsum(v for _, v in before.values())
    if abs(math.fsum(out.values()) - whole) > 1e-6 * max(1, abs(whole), abs(v0)):
        raise DataError('The parts of the change do not add up, so nothing is shown')
    return out, whole


# -- rows that look wrong -------------------------------------------------------------------------------
def anomalies(table, values=(), by=None, name=None, day=None, number=None, days=7, today=None):
    """[(row, kind, column, what, weight)]. These are rows to look at, not mistakes."""
    out, rows = [], table.rows
    group = table.index(by) if by else None
    for text in values:
        at = table.index(text)
        there = defaultdict(list)
        for r, row in enumerate(rows):
            if (v := to_number(row[at])) is not None and not blank(row[at]):
                there[tables.fold(tables.show(row[group])) if group is not None else ''].append((r, v))
        for key, listed in there.items():
            numbers = [v for _, v in listed]
            if len(numbers) >= 8:
                # amounts of money are spread over powers of ten, so compare them by ratio when all are positive
                low, half, high = tables.quartiles(numbers)
                scaled = min(numbers) > 0 and (max(numbers) > 20 * half or high - half > 1.3 * (half - low))
                points = [math.log(v) for v in numbers] if scaled else numbers
                middle = statistics.median(points)
                spread = 1.4826 * statistics.median(abs(v - middle) for v in points)
                if not spread:
                    spread = 1.2533 * statistics.fmean(abs(v - middle) for v in points)
                for (r, v), p in zip(listed, points):
                    if spread and abs(p - middle) > (4 if len(numbers) < 30 else 4.5) * spread:
                        usual = statistics.median(numbers)
                        times = f'，约为中位数的 {v / usual:.1f} 倍' if usual and v / usual > 0 else ''
                        out.append((r, '数值异常', text, f'{tables.show(v)}，{"这一组" if group is not None else "一般"}约 {tables.show(usual)}{times}',
                                    abs(p - middle) / spread))
            negative = sum(v < 0 for v in numbers)
            if negative and negative <= max(1, .03 * len(numbers)):
                out += [(r, '符号异常', text, f'{tables.show(v)} 是负数，其余几乎都是正数', 6) for r, v in listed if v < 0]
    if values and (name or day):
        at, who, when = table.index(values[0]), table.index(name) if name else None, table.index(day) if day else None
        same = defaultdict(list)
        for r, row in enumerate(rows):
            v = to_number(row[at])
            if v and (who is None or not blank(row[who])):
                same[v, tables.fold(tables.show(row[who])) if who is not None else ''].append((None if when is None or blank(row[when]) else tables.comparable(row[when], 'date'), r))
        for (v, _), listed in same.items():
            listed.sort(key=lambda i: (i[0] is None, i[0] or 0, i[1]))
            for (d0, r0), (d1, r1) in zip(listed, listed[1:]):
                if (d0 is None or d1 is None or d1 - d0 <= days) and (when is None or d0 is not None and d1 is not None):
                    # small round amounts come back every day
                    if len(listed) <= max(3, .02 * len(rows)):
                        gap = '' if d0 is None else '，同一天' if math.floor(d1) == math.floor(d0) else f'，相隔 {math.floor(d1) - math.floor(d0)} 天'
                        out.append((r1, '疑似重复', values[0], f'与第 {{{r0}}} 行{"同一对象、" if who is not None else ""}同金额 {tables.show(v)}{gap}', 8 if gap == '，同一天' else 5))
    if day:
        at = table.index(day)
        dates = [(r, tables.comparable(row[at], 'date')) for r, row in enumerate(rows) if not blank(row[at])]
        there = sorted(d for _, d in dates if d is not None)
        if len(there) >= 8:
            low, _, high = tables.quartiles(there)
            reach = max(62, 3 * (high - low))
            for r, d in dates:
                if d is None:
                    out.append((r, '日期看不懂', day, str(rows[r][at])[:30], 7))
                elif d < low - reach or d > high + reach:
                    out.append((r, '日期离群', day, f'{tables.show(d, "date")}，其他多在 {tables.show(low, "date")} 到 {tables.show(high, "date")}', 7))
                elif today is not None and d > today + 1 and there[len(there) // 2] <= today:
                    out.append((r, '日期在未来', day, tables.show(d, 'date'), 6))
    if number:
        at, seen = table.index(number), {}
        parsed = defaultdict(list)
        for r, row in enumerate(rows):
            if blank(row[at]):
                out.append((r, '编号为空', number, '', 4))
                continue
            text = tables.show(row[at]).replace(',', '') if is_number(row[at]) else str(row[at]).strip()
            if tables.fold(text) in seen:
                out.append((r, '编号重复', number, f'{text} 与第 {{{seen[tables.fold(text)]}}} 行相同', 8))
            else:
                seen[tables.fold(text)] = r
            if found := re.fullmatch(r'(.*?)(\d{1,12})', text):
                parsed[found[1], len(found[2]) if found[2].startswith('0') or found[1] else 0].append((int(found[2]), r))
        for (head, wide), listed in parsed.items():
            listed.sort()
            numbers = [n for n, _ in listed]
            if len(numbers) < 5 or numbers[-1] - numbers[0] > 1.3 * len(numbers) + 5:
                continue  # these are not numbered one after the other
            for (a, _), (b, r) in zip(listed, listed[1:]):
                if b - a > 1:
                    lost = [f'{head}{n:0{wide}d}' for n in range(a + 1, min(b, a + 6))]
                    out.append((r, '编号断开', number, f'前面缺 {b - a - 1} 个：{"、".join(lost)}{" 等" if b - a > 6 else ""}', 5))
    kinds = Counter(k for _, k, _, _, _ in out)
    return sorted(out, key=lambda i: (-i[4], i[0])), kinds
