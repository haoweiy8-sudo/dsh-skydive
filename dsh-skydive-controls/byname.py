"""Steps on the desktop that need no picture: a control is found by its name, in the window that is in front now.

This is what makes several things possible without asking the model each time: a turn goes on after a window has opened, a
sentence like "点击保存" runs at once, and work on the desktop can be kept as a flow and done again. The control is looked for
here, but it is pressed by the same code as any other click, with the same checks and the same questions to the user.
"""
import re
import time

import targets
from targets import TargetError

APPEAR_S = 4.0  # how long a control may take to show up after a window has changed
REPLAY_S = 12.0  # the same for a flow, which does not know how fast this computer is today
GAPS = {'drag': '拖动', 'stroke': '画线', 'circle': '画圈', 'ellipse': '画圈'}


def _windows(screen):
    """Windows where a control may be: the one in front, the one this task works in, then what is visible."""
    there = [root for root, _ in screen.windows()]
    order = [screen.front(), screen.keyboard(), *there[:5]]
    return [root for root in dict.fromkeys(order) if root and root in there and not screen.is_taskbar(root)]


def find(screen, label, window=0):
    """(window, control) for a name, or None when it is not there. Raises TargetError when several have that name."""
    for root in [window] if window else _windows(screen):
        waiting = screen.blocked(root)
        if waiting is not None:
            continue  # its dialog is another window, which is in the list too
        hits = [item for item in targets._unique(label, screen.controls(root)) if targets._covers(screen, root, item)]
        if len(hits) > 1:
            raise TargetError(f'Not clicked: {len(hits)} controls are named "{label[:60]}". Say which one with X and Y from a screenshot')
        if hits:
            return root, hits[0]
    return None


def patiently(look, seconds, check=lambda: None):
    """What `look` finds within some seconds. Its last TargetError counts when the time is over."""
    end = time.monotonic() + seconds
    while True:
        check()
        found = error = None
        try:
            found = look()
        except TargetError as problem:
            error = problem
        if found:
            return found
        if time.monotonic() >= end:
            if error:
                raise error
            return None
        time.sleep(.08)


def spot(screen, label, seconds, check=lambda: None, window=0):
    found = patiently(lambda: find(screen, label, window), seconds, check)
    if not found:
        raise TargetError(f'Not clicked: no control named "{label[:60]}" is in the windows in front' + targets._titles(screen)
                          + '. Look at the screenshot and give X and Y')
    return found


def _shape(title):
    """A window title without what changes from day to day: numbers, the mark of an unsaved file, how many tabs there are."""
    title = re.sub(r'^\W+|\W+$', '', re.sub(r'\d+', '#', str(title)))
    return targets.norm(re.sub(r'(?:和另外|and)\s*#\s*(?:个页面|more pages?)', '', title))


def window(screen, title, kind):
    """The window a recorded step belongs to: the same title, else the same but for numbers, else the only one of its kind."""
    there = [(root, name) for root, name in screen.windows() if not kind or screen.bg._class_name(root) == kind]
    exact = [root for root, name in there if name == title]
    if exact:
        return exact[0]
    alike = [root for root, name in there if _shape(name) == _shape(title)]
    if alike:
        return alike[0]
    # another document in the same program: "a.txt - 记事本" and "b.txt - 记事本"
    tail = re.split(r'\s[-–—]\s', str(title))[-1]
    same = [root for root, name in there if len(tail) > 1 and re.split(r'\s[-–—]\s', name)[-1] == tail]
    return same[0] if len(same) == 1 else 0


def step_of(cmd, touch):
    """A finished action as a step that can be done again, or None for what leaves no trace. `touch` says what was really used."""
    verb, args = cmd.verb.lower(), cmd.args
    place = {'window': touch.get('window', ''), 'class': touch.get('class', '')}
    if verb in GAPS:
        return {'op': 'gap', 'what': GAPS[verb]}
    if verb in targets.CLICKS:
        if touch.get('taskbar'):
            return {'op': 'open_app', 'text': touch.get('name', '')}
        if not touch.get('name'):
            return {'op': 'gap', 'what': '点没有名字的图标'}
        return {'op': verb, 'name': touch['name'], **place}
    if verb == 'type':
        return {'op': 'type', 'text': touch.get('text', ''), 'field': touch.get('field', ''), **place}
    if verb in ('press', 'hotkey'):
        keys = args.get('keys') or ()
        return {'op': 'keys', 'keys': [str(key).lower() for key in keys], **place} if keys else None
    if verb == 'scroll':
        return {'op': 'scroll', 'dx': args.get('dx') or 0, 'dy': args.get('dy') or 0, **place}
    if verb in ('open_app', 'open_url'):
        return {'op': verb, 'text': str(args.get('text') or '')}
    if verb == 'window':
        return {'op': 'window', 'action': str(args.get('action') or ''), 'text': str(args.get('text') or '')}
    if verb == 'wait_for' and 'did not appear' not in str(cmd.raw):
        return {'op': 'wait_for', 'text': str(args.get('text') or ''), 'ms': 30000}
    return None


def tidied(steps):
    """The steps of a flow without those that the next one makes needless."""
    out = []
    for step in steps:
        last = out[-1] if out else {}
        if step == last and step['op'] in ('open_app', 'open_url', 'window', 'wait_for'):
            continue
        if step['op'] == 'type' and last.get('op') == 'click' and step.get('field') and last.get('name') == step['field']:
            out.pop()  # the field is found by its name anyway
        out.append(step)
    return out


def says(step):
    """A step in the words of the user."""
    op, text = step.get('op'), str(step.get('text') or '')
    where = str(step.get('window') or '')[:24]
    return {'click': f'点「{step.get("name", "")[:20]}」', 'double_click': f'双击「{step.get("name", "")[:20]}」', 'right_click': f'右键点「{step.get("name", "")[:20]}」',
            'type': f'在「{(step.get("field") or where)[:20]}」输入文字', 'keys': '按 ' + '+'.join(step.get('keys') or ()), 'scroll': '滚动页面', 'open_app': f'打开 {text[:20]}',
            'open_url': '打开网页 ' + re.sub(r'^https?://(?:www\.)?', '', text)[:30], 'window': f'调整窗口 {text[:20]}', 'wait_for': f'等「{text[:20]}」出现'}.get(op, str(op))
