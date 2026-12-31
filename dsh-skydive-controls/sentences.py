"""Short complete sentences that are carried out here, without the model: "点击保存", "往下滚", "把记事本最大化", "在B站搜索猫",
"打开记事本，然后输入：你好". A sentence counts only as a whole. When one part of it is not known, the model gets all of it.
"""
import json
import re
from urllib.parse import quote

SITES = {'百度': 'https://www.baidu.com/s?wd={}', 'baidu': 'https://www.baidu.com/s?wd={}', '谷歌': 'https://www.google.com/search?q={}', 'google': 'https://www.google.com/search?q={}',
         '必应': 'https://www.bing.com/search?q={}', 'bing': 'https://www.bing.com/search?q={}', 'b站': 'https://search.bilibili.com/all?keyword={}', '哔哩哔哩': 'https://search.bilibili.com/all?keyword={}',
         'bilibili': 'https://search.bilibili.com/all?keyword={}', '知乎': 'https://www.zhihu.com/search?type=content&q={}', '淘宝': 'https://s.taobao.com/search?q={}', '京东': 'https://search.jd.com/Search?keyword={}',
         'github': 'https://github.com/search?q={}', 'youtube': 'https://www.youtube.com/results?search_query={}', '油管': 'https://www.youtube.com/results?search_query={}'}
KEYS = {'复制': 'ctrl+c', '粘贴': 'ctrl+v', '全选': 'ctrl+a', '撤销': 'ctrl+z', '撤回上一步': 'ctrl+z', '重做': 'ctrl+y', '恢复撤销': 'ctrl+y', '保存': 'ctrl+s', '保存文件': 'ctrl+s', '刷新': 'f5', '刷新页面': 'f5', '刷新网页': 'f5',
        '后退': 'alt+left', '返回上一页': 'alt+left', '前进': 'alt+right', '新建标签页': 'ctrl+t', '新标签页': 'ctrl+t', '打开新标签页': 'ctrl+t', '回车': 'enter', '按回车': 'enter', '按回车键': 'enter', '按一下回车': 'enter',
        '回到顶部': 'ctrl+home', '滚到顶部': 'ctrl+home', '到最上面': 'ctrl+home', '回到最上面': 'ctrl+home', '滚到最上面': 'ctrl+home', '滚到底部': 'ctrl+end', '滚到最下面': 'ctrl+end', '到最下面': 'ctrl+end', '拉到底': 'ctrl+end', '拉到最下面': 'ctrl+end'}
_BEGIN = r'(?:请|麻烦|帮我|帮忙|给我|你|现在|快|直接|先|再|就)*'
_END = r'(?:一下子?|吧|啊|呀|呢|了|好吗|谢谢)*'
_WINDOW = {'最小化': 'minimize', '收起来': 'minimize', '收起': 'minimize', '最大化': 'maximize', '全屏显示': 'maximize', '还原': 'restore', '恢复窗口': 'restore', '靠左': 'left', '放左边': 'left', '放到左边': 'left', '靠右': 'right', '放右边': 'right', '放到右边': 'right'}
_ACTS = '|'.join(sorted(_WINDOW, key=len, reverse=True))
_THIS = r'(?:当前|这个|现在的|该)?(?:窗口|界面)?'
_QUOTED = r'[「“"\'『](?P<{0}>[^」”"\'』]{{1,400}})[」”"\'』]'
_NAME = r'(?P<name>[^\s，,。；;、：:「」“”"\'『』]{1,24})'
# words that point at something only a person or the model can see
_VAGUE = re.compile(r'^(?:那|这|两个|几个|它|他|她|第|左|右|上|下|中间|旁边|最|红|蓝|绿|黄|黑|白|所有|全部|每个|一个|任意|随便)|的|(?:图片|视频|链接|文章|结果|头像|图标|位置|地方|那里|这里|一下$)$')
_LATER = re.compile(r'\s*(?:[，,；;。]\s*(?:然后|接着|再|之后|并且|并)?|然后|接着|之后再|并且)\s*')


def _step(verb, **args):
    from skydive_agent.types import ActionCommand
    return ActionCommand(verb, args, json.dumps({'verb': verb, **args}, ensure_ascii=False))


def one(phrase, opener=None):
    """The steps of a short sentence, or None."""
    phrase = str(phrase).strip().strip('。.!！~～ ')
    if not phrase or len(phrase) > 440:
        return None
    found = re.fullmatch(rf'{_BEGIN}(?:在|往|到)?\s*(?:{_QUOTED.format("a")}|(?P<b>[^\s，,。：:「“"]{{1,16}}))?\s*(?:里面|里|中|内|上)?\s*(?:输入|填写|填上|填入|打字|写上|写入)\s*(?:[:：]\s*(?P<text>.{{1,400}})|{_QUOTED.format("c")})(?P<enter>\s*(?:并|然后|再|，|,)*\s*(?:按)?(?:回车|确认键|enter))?', phrase, re.S | re.I)
    if found:
        text, where = found['text'] or found['c'], (found['a'] or found['b'] or '').strip()
        if re.fullmatch(r'(?:这里|这儿|里面|那里|当前窗口|文档|窗口)?', where):
            where = ''
        steps = [_step('type', text=text.strip(' ”」"') if found['text'] else text, into=where)]
        return steps + ([_step('hotkey', keys=['enter'], into='')] if found['enter'] else [])
    bare = re.sub(r'\s+', '', phrase)
    small = re.fullmatch(rf'{_BEGIN}(.+?){_END}', bare)
    small = small[1] if small else bare
    if small in KEYS:
        return [_step('hotkey', keys=KEYS[small].split('+'), into='')]
    if re.fullmatch(r'(?:显示|回到|返回)桌面|(?:最小化|收起)(?:所有|全部)的?窗口|(?:所有|全部)窗口(?:都)?最小化', small):
        return [_step('window', action='minimize', text='all')]
    found = (re.fullmatch(rf'(?:把|将)(?P<name>.{{1,24}}?)(?:窗口)?(?P<act>{_ACTS})', small) or re.fullmatch(rf'(?P<act>最小化|最大化|还原)(?P<name>.{{0,24}}?)(?:窗口)?', small)
             or re.fullmatch(rf'(?P<name>.{{0,24}}?)窗口(?P<act>{_ACTS})', small))
    if found:
        name = re.sub(rf'^{_THIS}$', '', found['name'] or '')
        return None if '和' in name or _VAGUE.search(name) else [_step('window', action=_WINDOW[found['act']], text=name)]
    found = re.fullmatch(r'(?:切换到|切到|切回|调出|回到)(?P<name>.{1,24}?)(?:窗口|那边)?', small)
    if found and not _VAGUE.search(found['name']) and not re.search(r'页|标签|顶|底|模式|文件夹|主界面|上', found['name']):
        return [_step('window', action='front', text=found['name'])]
    found = re.fullmatch(r'(?:页面|网页|窗口)?(?:往|向)?(?P<way>下|上)(?:面)?(?:滚动?|翻页?|滑动?|拉)(?P<far>一?点儿?|一页|一些|多点)?', small)
    if found:
        far = 300 if '点' in (found['far'] or '') and '多' not in found['far'] else 700
        return [_step('scroll', dx=0, dy=far if found['way'] == '下' else -far)]
    found = re.fullmatch(rf'(?:打开|用|在|去|到|上)?(?P<site>{"|".join(sorted(map(re.escape, SITES), key=len, reverse=True))})(?:网站|网页)?(?:上|里|里面)?(?:搜索?|查找?|找)(?:一下|一搜)?(?P<what>.{{1,60}})', phrase, re.I) \
        or re.fullmatch(rf'{_BEGIN}(?:打开|用|在|去|到|上)?(?P<site>{"|".join(sorted(map(re.escape, SITES), key=len, reverse=True))})(?:网站|网页)?(?:上|里|里面)?(?:搜索?|查找?|找)(?:一下|一搜)?\s*(?P<what>.{{1,60}})', phrase, re.I)
    if found:
        what = found['what'].strip(' 「」“”"\':：')
        if what and not re.search(r'然后|并且|[，,。；;]|最(?:便宜|贵|新|热|高|低)|第[一二三四五1-9]|整理|总结|列|告诉我|多少|哪', what):
            return [_step('open_url', text=SITES[found['site'].lower()].format(quote(what)))]
        return None
    found = re.fullmatch(rf'{_BEGIN}(?P<how>点击|点一下|点|单击|双击|按下|按一下)\s*(?:{_QUOTED.format("quoted")}|{_NAME}?)\s*(?:按钮|选项卡?|标签页?|菜单|链接)?{_END}', phrase)
    if found:
        name = found['quoted'] or re.sub(r'^开(?=.)|(?<=.)(?:按钮|选项卡?|标签页?|菜单|链接)$', '', found['name'] or '')
        if name and (found['quoted'] or not _VAGUE.search(name)):
            return [_step('double_click' if found['how'] == '双击' else 'click', label=name)]
        return None
    command = opener(phrase) if opener else None
    return [command] if command else None


def commands(phrase, opener=None):
    """The steps of a sentence with one or several parts, or None when any part of it needs the model."""
    whole = one(phrase, opener)
    if whole:
        return whole
    text = str(phrase).strip().strip('。.!！ ')
    parts, rest = [], text
    # what is typed goes on to the end of the sentence, commas included
    typed = re.search(r'(?:输入|填写|填上|填入|写上|写入)\s*[:：]', text)
    head, tail = (text[:typed.start()], text[typed.start():]) if typed else (text, '')
    if tail:
        cut = max((m.end() for m in _LATER.finditer(head)), default=0)
        head, tail = head[:cut], text[cut:]
    for part in _LATER.split(head):
        if part.strip():
            parts.append(part)
    if tail:
        parts.append(tail)
    if not 2 <= len(parts) <= 6:
        return None
    out = []
    for part in parts:
        steps = one(part, opener)
        if not steps:
            return None
        out += steps
    return out
