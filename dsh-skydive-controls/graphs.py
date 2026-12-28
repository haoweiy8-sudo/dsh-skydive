"""Where the boxes of a relationship diagram go. Plain calculation; excel.py draws the result with real shapes."""
from collections import defaultdict, deque
import math

import tables

MAX_NODES, MAX_EDGES = 120, 220
KINDS = {'tree': 'tree', '树': 'tree', '树状': 'tree', '组织架构': 'tree', 'org': 'tree', 'hierarchy': 'tree', '层级': 'tree',
         'flow': 'flow', '流程': 'flow', 'layered': 'flow', '流程图': 'flow',
         'network': 'network', '网络': 'network', 'force': 'network', '关系': 'network', '关系图': 'network',
         'circle': 'circle', '环形': 'circle', '圆形': 'circle', 'radial': 'circle',
         'two sides': 'sides', 'bipartite': 'sides', 'sides': 'sides', '两侧': 'sides', '对应': 'sides', 'auto': '',
         '自动': '', '': ''}


class Graph:
    """Named nodes in their first order, and edges [from, to, label, weight]."""

    def __init__(self, edges, nodes=()):
        self.names, self.group, self.edges, self.dropped = [], {}, [], 0
        known, merged = {}, {}

        def add(name):
            name = str(name).strip()
            key = tables.fold(name)
            if key not in known:
                known[key] = name
                self.names.append(name)
            return known[key]
        for node in nodes or ():
            if isinstance(node, dict):
                name = next((node[k] for k in ('name', 'id', 'label', 'text') if node.get(k) not in (None, '')), None)
                if name is not None:
                    self.group[add(name)] = str(node.get('group') or node.get('type') or '').strip()
            elif str(node).strip():
                add(node)
        for edge in edges:
            if isinstance(edge, dict):
                a, b = (next((edge[k] for k in keys if edge.get(k) not in (None, '')), None)
                        for keys in (('from', 'source', 'a', 'parent', 'start'), ('to', 'target', 'b', 'child', 'end')))
                label, weight = edge.get('label') or edge.get('text') or '', edge.get('weight', edge.get('value'))
            else:
                a, b, label, weight = (*edge, '', None, None, None)[:4] if len(edge) > 2 else (*edge, '', None)
                if tables.is_number(label) and weight is None:
                    label, weight = '', label
            if tables.blank(a) or tables.blank(b):
                continue
            a, b = (add(tables.show(a).replace(',', '') if tables.is_number(a) else a),
                    add(tables.show(b).replace(',', '') if tables.is_number(b) else b))
            if a == b:
                continue
            weight = tables.to_number(weight)
            old = merged.get((a, b, str(label or '')))
            if old:
                old[3] = (old[3] or 1) + (weight or 1) if weight is not None or old[3] is not None else 2
            else:
                merged[a, b, str(label or '')] = edge = [a, b, str(label or '')[:40], weight]
                self.edges.append(edge)
        if len(self.edges) > MAX_EDGES or len(self.names) > MAX_NODES:
            self._cut()

    def _cut(self):
        """Keep the strongest connections of the most connected nodes."""
        strength = defaultdict(float)
        for a, b, _, weight in self.edges:
            strength[a] += abs(weight or 1)
            strength[b] += abs(weight or 1)
        before = len(self.names), len(self.edges)
        keep = set(sorted(self.names, key=lambda n: -strength[n])[:MAX_NODES])
        self.edges = sorted((e for e in self.edges if e[0] in keep and e[1] in keep),
                            key=lambda e: -abs(e[3] or 1))[:MAX_EDGES]
        used = {n for e in self.edges for n in e[:2]}
        self.names = [n for n in self.names if n in used]
        self.dropped = before[0] - len(self.names), before[1] - len(self.edges)

    def degree(self):
        out = dict.fromkeys(self.names, 0)
        for a, b, *_ in self.edges:
            out[a] += 1
            out[b] += 1
        return out

    def kind(self):
        """The layout that suits these connections."""
        parents, sources, targets = defaultdict(set), {e[0] for e in self.edges}, {e[1] for e in self.edges}
        for a, b, *_ in self.edges:
            parents[b].add(a)
        if self.edges and all(len(p) == 1 for p in parents.values()) and not self.cyclic():
            return 'tree'
        if not sources & targets and self.edges:
            return 'sides' if len(self.names) <= 60 else 'network'
        return ('flow' if not self.cyclic() and len(self.names) <= 40 and len(self.edges) <= 1.1 * len(self.names)
                else 'network')

    def cyclic(self):
        waiting = dict.fromkeys(self.names, 0)
        after = defaultdict(list)
        for a, b, *_ in self.edges:
            waiting[b] += 1
            after[a].append(b)
        ready, seen = deque(n for n, w in waiting.items() if not w), 0
        while ready:
            seen += 1
            for b in after[ready.popleft()]:
                waiting[b] -= 1
                if not waiting[b]:
                    ready.append(b)
        return seen < len(self.names)


def size(text):
    """(width, height) in points of the box for a name, wrapped after about 14 wide characters."""
    wide = sum(1 if ord(c) > 0x2E7F else .56 for c in text)
    lines = max(1, math.ceil(wide / 14))
    return min(14, max(4, wide)) * 11.5 + 22, lines * 15 + 14


def layout(graph, kind=''):
    """(kind, {name: (x, y, width, height)}) with the upper left corner of every box in points."""
    kind = KINDS.get(str(kind or '').strip().lower(), '') or graph.kind()
    if kind == 'network' and len(graph.edges) >= len(graph.names) and graph.kind() == 'sides':
        kind = 'sides'  # regions and products, all connected with each other: in a net the lines are a tangle
    boxes = {name: size(name) for name in graph.names}
    place = {'tree': _tree, 'flow': _flow, 'sides': _sides, 'circle': _circle, 'network': _network}[kind](graph, boxes)
    left, top = (min(x - boxes[n][0] / 2 for n, (x, y) in place.items()),
                 min(y - boxes[n][1] / 2 for n, (x, y) in place.items()))
    return kind, {n: (x - left - boxes[n][0] / 2, y - top - boxes[n][1] / 2, *boxes[n]) for n, (x, y) in place.items()}


def _tree(graph, boxes):
    children, parent = defaultdict(list), {}
    for a, b, *_ in graph.edges:
        if b not in parent and a != b:
            parent[b] = a
            children[a].append(b)
    roots = [n for n in graph.names if n not in parent] or graph.names[:1]
    wide = max((len(children[n]) for n in graph.names), default=0)
    leaves = sum(not children[n] for n in graph.names)
    sideways = leaves > 9 or wide > 9  # many leaves read better one below the other
    levels, place, cursor = defaultdict(float), {}, 0.0
    depth, todo, seen = {}, deque((r, 0) for r in roots), set()
    while todo:
        n, d = todo.popleft()
        if n in seen:
            continue
        seen.add(n)
        depth[n] = d
        levels[d] = max(levels[d], boxes[n][0 if sideways else 1])
        todo.extend((c, d + 1) for c in children[n])
    for n in graph.names:  # what hangs in a circle has no root
        if n not in depth:
            depth[n] = 0
            levels[0] = max(levels[0], boxes[n][0 if sideways else 1])
            roots.append(n)
    along, at = {}, 0.0
    for d in range(max(levels) + 1):
        along[d] = at + levels[d] / 2
        at += levels[d] + (70 if sideways else 46)

    def put(n, stack):
        nonlocal cursor
        below = [c for c in children[n] if c not in place and c not in stack]
        room = boxes[n][1 if sideways else 0]
        if below:
            spots = [put(c, stack | {n}) for c in below]
            middle = (spots[0] + spots[-1]) / 2
        else:
            middle = cursor + room / 2
            cursor += room + (12 if sideways else 20)
        place[n] = (along[depth[n]], middle) if sideways else (middle, along[depth[n]])
        return middle
    for root in roots:
        if root not in place:
            put(root, frozenset())
    return place


def _layers(graph):
    """The longest way from a start, with the edges that close a circle left out."""
    after, state, forward = defaultdict(list), {}, []
    for a, b, *_ in graph.edges:
        after[a].append(b)
    for first in graph.names:
        if first in state:
            continue
        stack = [(first, iter(after[first]))]
        state[first] = 1
        while stack:
            node, rest = stack[-1]
            following = next(rest, None)
            if following is None:
                state[node] = 2
                stack.pop()
            elif state.get(following) != 1:
                forward.append((node, following))
                if following not in state:
                    state[following] = 1
                    stack.append((following, iter(after[following])))
    layer = dict.fromkeys(graph.names, 0)
    for _ in graph.names:
        changed = False
        for a, b in forward:
            if layer[b] < layer[a] + 1:
                layer[b], changed = layer[a] + 1, True
        if not changed:
            break
    return layer, forward


def _flow(graph, boxes):
    layer, forward = _layers(graph)
    rows = defaultdict(list)
    for n in graph.names:
        rows[layer[n]].append(n)
    near = defaultdict(list)
    for a, b in forward:
        near[a].append(b)
        near[b].append(a)
    for turn in range(12):  # put every box near the middle of its neighbours, so that fewer lines cross
        order = {n: i / max(1, len(row) - 1) if len(row) > 1 else .5 for row in rows.values()
                 for i, n in enumerate(row)}
        for d in (sorted(rows) if turn % 2 == 0 else sorted(rows, reverse=True)):
            side = d - 1 if turn % 2 == 0 else d + 1

            def middle(n):
                spots = [order[m] for m in near[n] if layer[m] == side]
                return sum(spots) / len(spots) if spots else order[n]
            rows[d].sort(key=middle)
            order.update({n: i / max(1, len(rows[d]) - 1) if len(rows[d]) > 1 else .5 for i, n in enumerate(rows[d])})
    place, y = {}, 0.0
    widest = max(sum(boxes[n][0] + 28 for n in row) for row in rows.values())
    for d in sorted(rows):
        high, room = max(boxes[n][1] for n in rows[d]), sum(boxes[n][0] + 28 for n in rows[d])
        x = (widest - room) / 2
        for n in rows[d]:
            place[n] = x + 14 + boxes[n][0] / 2, y + high / 2
            x += boxes[n][0] + 28
        y += high + 52
    return place


def _sides(graph, boxes):
    sources = {e[0] for e in graph.edges}
    left, right = [n for n in graph.names if n in sources], [n for n in graph.names if n not in sources]
    near = defaultdict(list)
    for a, b, *_ in graph.edges:
        near[a].append(b)
        near[b].append(a)
    for _ in range(8):
        for one, other in ((right, left), (left, right)):
            at = {n: i for i, n in enumerate(other)}
            one.sort(key=lambda n: sum(at[m] for m in near[n] if m in at) / max(1, sum(m in at for m in near[n])))
    place, wide = {}, [max((boxes[n][0] for n in side), default=0) for side in (left, right)]
    tall = [sum(boxes[n][1] + 16 for n in side) for side in (left, right)]
    for side, x, own in ((left, wide[0] / 2, tall[0]),
                         (right, wide[0] + max(160, min(320, max(tall) * .5)) + wide[1] / 2, tall[1])):
        gap, y = (max(tall) - own) / max(1, len(side)), 0.0
        for n in side:
            place[n] = x, y + gap / 2 + 8 + boxes[n][1] / 2
            y += boxes[n][1] + 16 + gap
    return place


def _circle(graph, boxes):
    degree = graph.degree()
    hub = max(graph.names, key=lambda n: degree[n])
    rim = ([n for n in graph.names if n != hub] if len(graph.names) > 3 and degree[hub] >= .7 * (len(graph.names) - 1)
           else list(graph.names))
    place = {} if len(rim) == len(graph.names) else {hub: (0.0, 0.0)}
    wide = max(boxes[n][0] for n in graph.names)
    tall = max(boxes[n][1] for n in graph.names)
    across = max(150.0, len(rim) * (wide * .55 + 16) / (2 * math.pi), wide * 1.5)
    down = max(110.0, len(rim) * (tall + 14) / (2 * math.pi) * 1.25, across * .62)
    for i, n in enumerate(rim):
        turn = 2 * math.pi * i / len(rim) - math.pi / 2
        place[n] = across * math.cos(turn), down * math.sin(turn)
    return _apart(place, boxes)


def _network(graph, boxes):
    """Springs along the lines and a push between all boxes, from a fixed start, so that it looks the same every time."""
    names, at = graph.names, {n: i for i, n in enumerate(graph.names)}
    count = len(names)
    if count == 1:
        return {names[0]: (0.0, 0.0)}
    degree = graph.degree()
    ranked = sorted(names, key=lambda n: -degree[n])
    spot = [[0.0, 0.0] for _ in names]
    for i, n in enumerate(ranked):  # a sunflower: the most connected in the middle
        reach, turn = 60 * math.sqrt(i + .5), i * 2.39996
        spot[at[n]] = [reach * math.cos(turn), reach * math.sin(turn)]
    ideal, pairs = 118.0, [(at[a], at[b]) for a, b, *_ in graph.edges]
    turns = 260 if count <= 60 else 140
    for turn in range(turns):
        heat = 60 * (1 - turn / turns) + 1
        push = [[0.0, 0.0] for _ in names]
        for i in range(count):
            xi, yi = spot[i]
            for j in range(i):
                dx, dy = xi - spot[j][0], (yi - spot[j][1]) * 1.4
                far = dx * dx + dy * dy or .01
                force = min(ideal * ideal / far, 40)
                dx, dy = dx * force, dy * force
                push[i][0] += dx; push[i][1] += dy
                push[j][0] -= dx; push[j][1] -= dy
        for i, j in pairs:
            dx, dy = spot[i][0] - spot[j][0], spot[i][1] - spot[j][1]
            pull = math.hypot(dx, dy) / ideal
            push[i][0] -= dx * pull; push[i][1] -= dy * pull
            push[j][0] += dx * pull; push[j][1] += dy * pull
        for i in range(count):
            dx, dy = push[i][0] - spot[i][0] * .12, push[i][1] - spot[i][1] * .2
            length = math.hypot(dx, dy) or 1
            step = min(length, heat)
            spot[i][0] += dx / length * step
            spot[i][1] += dy / length * step
    return _apart({n: tuple(spot[at[n]]) for n in names}, boxes)


def _apart(place, boxes, gap=14):
    """Move boxes until none covers another."""
    place, names = {n: list(p) for n, p in place.items()}, list(place)
    for _ in range(200):
        moved = False
        for i, a in enumerate(names):
            for b in names[:i]:
                dx, dy = place[a][0] - place[b][0], place[a][1] - place[b][1]
                x, y = (boxes[a][0] + boxes[b][0]) / 2 + gap - abs(dx), (boxes[a][1] + boxes[b][1]) / 2 + gap - abs(dy)
                if x > 0 and y > 0:
                    moved = True
                    axis, much = (0, x) if x < y * 1.2 else (1, y)
                    side = 1 if (dx, dy)[axis] >= 0 else -1
                    place[a][axis] += side * much / 2
                    place[b][axis] -= side * much / 2
        if not moved:
            break
    return {n: tuple(p) for n, p in place.items()}


def route(a, b, boxes, kind, sideways=False):
    """(side where the line leaves a, side where it reaches b, places for its label). Sides as Office counts them: 1 top, 2 left, 3 bottom, 4 right."""
    (ax, ay, aw, ah), (bx, by, bw, bh) = boxes[a], boxes[b]
    acx, acy, bcx, bcy = ax + aw / 2, ay + ah / 2, bx + bw / 2, by + bh / 2
    if kind in ('tree', 'flow') and not sideways:
        low, high = min(ay + ah, by + bh), max(ay, by)

        def crossed(x):
            return sum(y < high and y + h > low and left < x < left + w
                       for n, (left, y, w, h) in boxes.items() if n not in (a, b))
        if by >= ay + ah and not (crossed(acx) or crossed(bcx)):
            return 3, 1, [(bcx, by - 14), ((acx + bcx) / 2, (ay + ah + by) / 2), (acx, ay + ah + 12)]
        right, left = max(ax + aw, bx + bw) + 18, min(ax, bx) - 18
        if crossed(left) < crossed(right):
            return 2, 2, [(left, (acy + bcy) / 2)]
        return 4, 4, [(right, (acy + bcy) / 2)]
    dx, dy = bcx - acx, bcy - acy
    across, down = abs(dx) - (aw + bw) / 2, abs(dy) - (ah + bh) / 2
    if across >= down:
        sides, start, end = ((4, 2), (ax + aw, acy), (bx, bcy)) if dx >= 0 else ((2, 4), (ax, acy), (bx + bw, bcy))
    else:
        sides, start, end = ((3, 1), (acx, ay + ah), (bcx, by)) if dy >= 0 else ((1, 3), (acx, ay), (bcx, by + bh))
    spots = []
    for t in (.5, .36, .64, .24, .76):
        bend = t * t * (3 - 2 * t) if kind == 'sides' else t
        spots.append((start[0] + (end[0] - start[0]) * t, start[1] + (end[1] - start[1]) * bend))
    return *sides, spots


def is_sideways(graph, boxes):
    """Whether a tree grows to the right instead of downwards."""
    return (bool(graph.edges) and len({round(x + w / 2) for x, _, w, _ in boxes.values()}) < len({round(y + h / 2)
            for _, y, _, h in boxes.values()}) and max(y for _, y, *_ in boxes.values()) > 0
            and not any(abs(boxes[a][0] + boxes[a][2] / 2 - boxes[b][0] - boxes[b][2] / 2) < 1
                        for a, b, *_ in graph.edges))
