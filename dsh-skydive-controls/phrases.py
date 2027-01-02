"""Whole sentences that control Skydive itself: close yourself, do this afterwards, go on.

They are recognised here, without the model, and only when they are the complete request or its clear beginning or end.
"""
import re

import work

_NOISE = re.compile(r'[\s,，。.!！?？、;；:：~～…「」"“”]+')
_SELF = r'(?:你自己|自己|自身|(?:这个|那个|你的)?浮条|(?:dsh)?skydive)'
# How people begin and end such a sentence when they speak.
_LEAD = (r'(?:啊|嗯|哎|唉|诶|欸|呃|额|哦|噢|喂|嘿|哥|那|好的?|行|ok|算了|没事|这样吧|我说|我(?:让|叫|要|想让|想要|想|希望)|给我|快点?|赶紧|赶快|马上|立刻'
         r'|能不能|可不可以|可以|能|会|直接|请|麻烦|帮我|你自己|自己|现在|你|就|再|先|自动)*')
_TAIL = r'(?:掉|了|吧|啊|呀|呢|嘛|吗|么|一下|即可|就行|好吗|行吗|行不行|好不好|可以吗|(?:很|这么|那么|有这么|有那么)?难吗|试试|看看|给我看|谢谢|快点)*'
_SHUT = r'(?:关掉|关闭|关了|关上|退出|干掉|杀掉|结束掉|关)'
_CLOSE = (rf'{_LEAD}(?:{_SHUT}(?:{_SELF}|你)|把(?:{_SELF}|你)给?{_SHUT}|{_SELF}{_SHUT}|自我关闭){_TAIL}'
          r'|(?:please)?(?:close|quit|exit)(?:yourself|(?:dsh)?skydive)(?:please)?')
CLOSE = re.compile(rf'{_CLOSE}|{_LEAD}退出(?:吧|了|啊)*|exit|quit', re.I)
# Any other way to say it goes to the model, which can close the bar only when the user's own words speak of it.
_GONE = re.compile(r'(?:干掉|杀掉|结束掉)(?:你|自己)|(?:你|自己)给?(?:干掉|杀掉|结束掉)|关(?!于|键|系|注|联|心|机|卡|节)|退出|退下|消失|离开|走开|下线|下班|再见|拜拜|閉じ|終了|\b(?:close|quit|exit|shut|leave|go away|bye)\b', re.I)
_AFTER = r'(?:(?:等|全部|全|都|任务|事情|你|这些|这个|弄|忙)*(?:做完|完成|弄完|搞定|结束|处理完|干完|忙完|整理完|[\u4e00-\u9fff]完)(?:了|之后|以后|后)+|(?:做完|完成|弄完|搞定|处理完)|然后|最后|以后|之后|后|接着|and|then|afterwards|when(?:you\'?re)?done)'
CLOSE_AFTER = re.compile(rf'(?P<goal>.*?)(?:{_AFTER})+(?:{_CLOSE})', re.I | re.S)
KEEP = re.compile(r'(?:先)?(?:不要|不用|不|别|先别)(?:关|关闭|退出)(?:了|掉|啊|吧)*|留着|(?:dont|don\'t)close', re.I)
CONTINUE = re.compile(r'(?:请|你|那就?|好的?)*(?:继续|接着)(?:刚才的?|上次的?|之前的?|没做完的?)?(?:任务|工作|事情?)?(?:做|干|来|弄|执行|完成)?(?:下去|吧|啊|一下)*'
                      r'|(?:please)?(?:continue|goon|carryon|resume)', re.I)
_LATER = re.compile(r'^\s*(?:(?:等|你|这个|这些|全部|任务|都)*(?:做完|完成|弄完|搞定|忙完)(?:了|之后|以后|后)*[\s,，、]*(?:再|就|请)?'
                    r'|接下来|接着|然后|之后|下一个任务|下一件事|排队|after\s+that|then|next)[\s,，、:：]*(?P<rest>.+)$', re.I | re.S)
DROP = re.compile(r'(?:取消|清空|清除|不要|删掉)(?:掉)?(?:排队的?|后面的?|剩下的?|队列里?的?)(?:任务|事情?|全部)?(?:了|吧)?', re.I)


_KEYS = {'ctrl': 'Ctrl', 'control': 'Ctrl', 'alt': 'Alt', 'shift': 'Shift', 'enter': '回车', 'return': '回车', 'esc': 'Esc',
         'escape': 'Esc',
         'tab': 'Tab', 'space': '空格', 'backspace': '退格', 'delete': 'Delete'}


def doing(verb, args, name=''):
    """What an action does, in a few words for the user; '' for steps that say nothing. Typed text is never repeated."""
    text = ' '.join(str(args.get('text') or '').split())
    text, name = (part if len(part) <= 24 else part[:23] + '…' for part in (text, ' '.join(name.split())))
    if verb in ('click', 'double_click', 'right_click'):
        return {'click': '点击', 'double_click': '双击', 'right_click': '右键点'}[verb] + (f'「{name}」' if name else '')
    if verb == 'type':
        return f'在「{name}」里输入' if name else '输入文字'
    if verb in ('press', 'hotkey'):
        keys = args.get('keys') or args.get('key') or ()
        keys = [keys] if isinstance(keys, str) else keys
        return '按 ' + '+'.join(_KEYS.get(str(key).lower(), str(key).upper() if len(str(key)) == 1 else str(key))
                               for key in keys) if keys else ''
    if verb == 'open_url':
        site = re.match(r'(?:https?://)?(?:www\.)?([^/?#\s]+)', str(args.get('text') or ''))
        return f'打开网页 {site[1][:40]}' if site else '打开网页'
    if verb == 'open_app':
        return f'打开 {text}'
    if verb == 'mark':
        return f'圈出「{text}」'
    if verb == 'window':
        how = {'minimize': '最小化', 'maximize': '最大化', 'restore': '还原', 'front': '调出', 'smaller': '缩小', 'larger': '放大',
               'left': '靠左放', 'right': '靠右放'}
        return f'{how.get(str(args.get("action") or "").lower(), "调整")} {text or "窗口"}'
    if verb == 'wait_for':
        return f'等「{text}」出现'
    if verb == 'game':
        return '下象棋'
    if verb in work.VERBS:
        return work.doing(verb, args)
    return {'scroll': '滚动页面', 'drag': '拖动', 'stroke': '画线', 'circle': '画圈', 'ellipse': '画圈', 'wait': '等一下',
            'note': '记下来，后面要用', 'look': '看屏幕', 'help': '查用法', 'close_self': '关闭自己'}.get(verb, '')


def plain(text):
    return _NOISE.sub('', str(text))


# People say it several times in a row when something goes wrong: "停停停", "别点了", "快停下".
STOP = re.compile(r'(?:你|快点?|赶紧|马上|先|给我|都?说了|啊|哎)*(?:停(?:下来|下|止任务|止|一下|手)?|住手|(?:别|不要)(?:再)?(?:动|点|弄|搞|乱点|乱动)|stop(?:it)?)+'
                  r'(?:了|吧|啊|呀|掉)*', re.I)


def is_stop(text):
    words = plain(text)
    return any(STOP.fullmatch(words[:cut]) and (cut == len(words) or STOP.fullmatch(words[cut:]))
               for cut in range(1, len(words) + 1))


def is_close(text):
    return CLOSE.fullmatch(plain(text)) is not None


def speaks_of_closing(text):
    return _GONE.search(str(text)) is not None


def close_after(text):
    """The request without its last words when these ask Skydive to close itself afterwards, else None.

    An empty result means that the sentence asks for nothing else.
    """
    text = str(text).strip()
    if CLOSE_AFTER.fullmatch(plain(text)) is None:
        return None
    # Find the shortest beginning of the original text whose rest is only the wish, so that its punctuation stays.
    for cut in range(len(text)):
        rest = CLOSE_AFTER.fullmatch(plain(text[cut:]))
        if rest is not None and not rest['goal']:
            return text[:cut].rstrip(' \t\r\n,，。.;；、')
    return None


def later(text):
    """What to do after the running task, or None when the words change the running task."""
    match = _LATER.match(str(text))
    rest = match['rest'].strip() if match else ''
    return rest if len(plain(rest)) >= 2 and CONTINUE.fullmatch(plain(text)) is None else None


def is_continue(text):
    return CONTINUE.fullmatch(plain(text)) is not None
