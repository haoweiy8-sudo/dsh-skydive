"""Decide when an action must wait for the user's approval, and notice when the user is active.

The rules look at what is really under the pointer (UI Automation) and at the keyboard target,
not at the model's own description. The model may additionally ask for confirmation itself.
Detection is best effort: an unnamed custom-drawn button cannot be recognised.
"""
from __future__ import annotations

from contextlib import nullcontext
import ctypes
from ctypes import wintypes
import os
import re
import threading
import time
from typing import NamedTuple

# Short control captions only: a paragraph that merely mentions "send" is not a button.
MAX_CAPTION = 40
_RISK = (
    ('send', re.compile(r'^(?:立即|确认|一键|继续|确定|现在|直接|全部|再次|重新|定时|加密|匿名|仍要|仍然|点击|(?:完成|保存|确认|同意)并)?'
                        r'(?:发送|发出|发表|发布|群发|回复|转发|提交|投递|寄出|签署)(?!.*(?:记录|设置|按钮|方式|失败|时间|对象))|'
                        r'^(?:立即|确认|马上)(?:申请|报名|预约|沟通)|^申请职位|'
                        r'^(?:送信|投稿|返信|転送|提出|公開)(?!済|トレイ|者|元|先|履歴|日)|^応募|を送信|'
                        r'\b(?:send|submit|publish|tweet|reply all|apply now|easy apply)\b|^(?:post|reply|share)$',
                        re.I)),
    ('delete', re.compile(r'删除|刪除|清空|清除全部|移除|抹掉|粉碎|格式化|卸载|注销账|丢弃|削除|消去|破棄|ごみ箱を空|'
                          r'\b(?:delete|erase|uninstall|format|empty (?:recycle bin|trash)|discard|remove)\b', re.I)),
    ('pay', re.compile(r'支付|付款|购买|下单|结算|转账|打款|提现|充值|购入|支払|購入|注文|決済|送金|振込|'
                       r'\b(?:pay|buy|purchase|checkout|place (?:your )?order|transfer|subscribe)\b', re.I)),
    ('system', re.compile(r'^(?:立即)?(?:关机|重启|注销|恢复出厂)|シャットダウン|再起動|サインアウト|ログアウト|'
                          r'\b(?:shut ?down|restart|sign out|log ?out|factory reset)\b', re.I)),
    ('grant', re.compile(r'^(?:同意|授权|允许|接受|許可|承認|承諾)(?:并.{0,6}|する)?$|\b(?:authorize|grant access|accept and)\b', re.I)),
)
_HARMLESS = re.compile(r'不(?:要)?(?:发送|删除|支付|提交|保存)|取消|撤销|しない|キャンセル|\b(?:cancel|undo|don.t)\b', re.I)
REASONS = {'send': '发送或提交', 'mail': '发出这封邮件', 'delete': '删除或移除', 'pay': '付款或购买', 'system': '关机、重启或注销',
           'grant': '授权或同意条款', 'names': '读不到按钮名称', 'unnamed': '认不出要操作的控件', 'move': '移动内容',
           'link': '打开可能直接生效的链接', 'command': '在命令行里执行', 'enter': '在网页或聊天软件里按回车（可能会提交或发送）', 'model': '模型请求确认',
           'usage': '用量提醒'}

# Enter submits in these places; in an editor or a search box it does not send anything to a person.
_MESSAGING = re.compile(r'微信|wechat|weixin|企业微信|\bqq\b|钉钉|dingtalk|飞书|lark|feishu|slack|teams|telegram|whatsapp|'
                        r'discord|messenger|\bsignal\b|\bline\b|skype|outlook|gmail|邮箱|邮件|\bmail\b|chatgpt|claude|gemini|'
                        r'deepseek|copilot|微博|weibo|twitter|评论|私信|聊天', re.I)
_EXPLORER = {'cabinetwclass', 'explorewclass', 'progman', 'workerw'}
_DIALOG = '#32770'
# Browsers and the many chat apps built on them: what Enter does there is up to the page.
_WEB = {'chrome_widgetwin_1', 'mozillawindowclass'}
_FIND = re.compile(r'搜索|查找|搜尋|地址|网址|検索|アドレス|\b(?:search|find|address|url|filter)\b|筛选', re.I)
_MENUS = {'#32768', 'Xaml_WindowedPopupClass', 'Microsoft.UI.Content.PopupWindowSiteBridge'}
_TERMINAL = re.compile(r'^(?:consolewindowclass|cascadia_hosting_window_class|mintty|putty)$', re.I)
# "OK" says nothing by itself; what it does is written next to it.
_AFFIRM = re.compile(r'^(?:是的?|好的?|确定|确认|继续|下一步|完成|执行|仍要继续|確定|確認|はい|続行|続ける|実行|完了|次へ|'
                     r'ok|okay|yes|yes to all|continue|confirm|proceed|go|done|next|got it)$', re.I)
_CONTEXT = (
    ('delete', re.compile(r'删除|刪除|移除|清空|卸载|格式化|抹掉|丢弃|覆盖|替换|放弃|削除|消去|破棄|上書き|置き換え|'
                          r'\b(?:delet\w+|remov\w+|eras\w+|uninstall\w*|discard\w*|overwrit\w+|replac\w+|permanently)\b', re.I)),
    ('pay', re.compile(r'付款|支付|转账|购买|下单|扣款|订阅|充值|支払|購入|注文|決済|送金|'
                       r'\b(?:pay\w*|purchas\w+|buy\w*|order|transfer\w*|subscri\w+|charg\w+)\b', re.I)),
    ('send', re.compile(r'发送|发布|发出|提交|群发|投递|公开|送信|投稿|提出|公開|応募|\b(?:send\w*|submit\w*|publish\w*|post\w*|shar(?:e|ing))\b', re.I)),
    ('grant', re.compile(r'授权|同意|许可|权限|許可|承認|\b(?:allow\w*|authoriz\w+|permission\w*|agree\w*)\b', re.I)),
    ('system', re.compile(r'关机|重启|注销|シャットダウン|再起動|サインアウト|\b(?:shut ?down|restart|sign out|log ?out)\b', re.I)),
)
_IDENT = (('send', re.compile(r'\b(?:send|submit|publish)\b', re.I)),
          ('delete', re.compile(r'\b(?:delete|erase|uninstall|trash)\b', re.I)),
          ('pay', re.compile(r'\b(?:pay|payment|purchase|checkout|buy|place order)\b', re.I)))
_SEARCH = re.compile(r'^(?:搜索|查找|搜尋|検索|search|find)', re.I)
_TRASH = re.compile(r'回收站|垃圾桶|废纸篓|ごみ箱|\b(?:recycle bin|trash|bin)\b', re.I)
_LINK = re.compile(r'(?:^|[/?&=])(?:delete|remove|unsubscribe|logout|signout|checkout|pay|purchase|transfer|confirm|approve|revoke|send)'
                   r'(?:$|[/.?&=])', re.I)


def caption_risk(name):
    """Return a reason key for a control caption, or None."""
    text = re.sub(r'\s+', ' ', str(name or '')).strip()
    if not text or len(text) > MAX_CAPTION or _HARMLESS.search(text):
        return None
    return next((key for key, pattern in _RISK if pattern.search(text)), None)


# -- what still needs the user's yes -------------------------------------------------------------------
# The user wants to be asked about important steps only. Payments, permanent deletion, shutting down, granting
# access and command lines always ask. For the rest the user's own request counts as the yes; a text on the screen
# never does.
_SEND_WORDS = re.compile(r'(?<![他她它们已刚人谁的有])(?:发送|发给|发到|发出|发布|发表|发个|发条|发一|发(?:消息|信息|微信|短信|邮件|私信|朋友圈|微博|帖)|群发|转发|'
                         r'回复|回信|回他|回她|提交|投递|寄出|寄给|告诉|留言给|送信|投稿|返信|提出)(?!的|过|记录|我|时间|失败|按钮|设置|箱|了吗)|'
                         r'\b(?:send|submit|reply|publish|post|tweet)\b', re.I)
_HOLD_BACK = re.compile(r'(?:不要|不能|别)(?:把|将).{1,16}(?:删|清|发|提交|扔|移除)|(?:不要|不用|不必|先不|暂不|(?<![分特区级类个])别|勿|不|没让你)\s*(?:直接|自动|急着|真的|马上|帮我|给\S{0,4})?\s*(?:发|提交|回复|投|寄|送|删|清)|草稿|'
                        r'先给我看|先让我看|让我看看再|等我(?:确认|看|检查)|问(?:一下|过)?我|我(?:确认|检查|看)(?:过|完|一下)?(?:后|再|之后)|'
                        r"\b(?:don'?t|do not|without) (?:send|submit|reply|publish|post|delet)|\bdraft\b|\bask me\b",
                        re.I)
_DELETE_WORDS = re.compile(r'删|清理|清掉|移除|丢掉|扔掉|削除|\b(?:delete|remove|clean up)\b', re.I)
_AI_CHAT = re.compile(r'chatgpt|claude|gemini|deepseek|copilot|kimi|豆包|通义|千问|文心|元宝|智谱|grok|即梦|可灵', re.I)
_ASKS_AI = re.compile(rf'{_AI_CHAT.pattern}|(?:问|让|叫|用)(?:一下)?\s*ai', re.I)
_LOOKUP = re.compile(r'搜|查|找|打开|登录|播放|看看|検索|\b(?:search|look up|find|open|play)\b', re.I)
_VAGUE = re.compile(r'(?:这个|那个|无名|未命名|没有名字的?|小|左边?|右边?|上面?|下面?|第.个|unnamed|the|this|that|small|\s)*'
                    r'(?:图标|按钮|控件|链接|东西|アイコン|ボタン|icon|button|control|link)?', re.I)
_WEIGHTY = re.compile(r'账号|账户|帐号|密码|安全|权限|隐私|条款|协议|合同|覆盖|批量|永久|不可(?:撤销|恢复)|注册|银行|'
                      r'\b(?:accounts?|passwords?|security|privacy|terms|agreement|contract|bulk|irreversibl\w+|permanent\w*)\b', re.I)


# "删除。" alone names nothing, and may be a misheard word; "发送了。" and "发了吗" tell or ask something and want nothing.
_BARE = re.compile(r'(?:请|帮我|麻烦|你|快|把|将|给我|它|这个?|那个?|这些|那些|吧|了|掉|一下|啊|呀|呢|嗯|好的?|都|全部?|除|\W)*')
_TOLD = re.compile(r'(?:发送|发出|发布|发表|提交|回复|投递|转发|寄出|发)(?:过|完|好|成功|出去)*了(?:吗|没有?|么)?[\s。.!！?？~～]*$|(?:是否|有没有|是不是|怎么|为什么|什么时候)\S{0,6}(?:发|提交|回复|投)')


def _names_nothing(request):
    """Whether a request says "delete" and not what."""
    return _BARE.fullmatch(_DELETE_WORDS.sub('', request)) is not None


def _only_told(request):
    """Whether sending is only spoken of, in every part of the request."""
    parts = [p for p in re.split(r'[，,；;。.!！?？\n]+', request) if _SEND_WORDS.search(p)]
    return bool(parts) and all(_TOLD.search(p) for p in parts)


def must_ask(reason, detail='', request='', title='', window_class=''):
    """Whether this step still needs a yes, given what the user has asked for in this task."""
    if reason == 'move':
        return False  # can be undone, and overwriting is asked by Windows itself, whose question is looked at again
    if reason in ('send', 'enter'):
        if _HOLD_BACK.search(request) or reason == 'send' and _only_told(request):
            return True
        return not (_SEND_WORDS.search(request) or _ASKS_AI.search(request) and _AI_CHAT.search(title)
                    or reason == 'enter' and _LOOKUP.search(request))
    if reason == 'delete':
        # In Explorer a plain delete goes to the bin. A drive without a bin makes Windows ask, and that question is
        # looked at again.
        to_bin = (window_class.lower() in _EXPLORER and not _TRASH.search(f'{title} {detail}')
                  and 'shift' not in detail.lower())
        return not (to_bin and _DELETE_WORDS.search(request) and not _names_nothing(request) and not _HOLD_BACK.search(request))
    return True


def worth_asking(text, request=''):
    """Whether a question of the model itself is put to the user; it likes to ask about ordinary steps too."""
    reasons = [reason for reason, pattern in _CONTEXT if pattern.search(text)]
    return bool(_WEIGHTY.search(text)) or any(reason != 'send' or must_ask('send', text, request) for reason in reasons)


def vague(label):
    return _VAGUE.fullmatch(str(label or '').strip()) is not None


def icon_risk(label):
    """What the model says about a control that Windows cannot name."""
    return caption_risk(label) or (None if _HARMLESS.search(label) else next(
        (reason for reason, pattern in (*_CONTEXT, ('delete', _TRASH)) if pattern.search(label)), None))


def plain_caption(name):
    """"是(Y)" and "&Yes" -> the words alone."""
    return re.sub(r'\s*\(&?\w\)|&', '', str(name or '')).strip(' .…')


def ident_words(ident):
    """btnDelete, submit_order -> separate words."""
    return re.sub(r'(?<=[a-z0-9])(?=[A-Z])|[_\-.]+', ' ', str(ident or '')).strip()


class Facts(NamedTuple):
    """What Windows says about one control: its texts, the developer's identifier and the text around it."""
    names: tuple = ()
    ident: str = ''
    around: str = ''


def facts_risk(facts):
    """(reason, caption) of a control, judged by every text it carries, not only by its name."""
    for name in facts.names:
        reason = caption_risk(name)
        if reason:
            return reason, name
    shown = next((name for name in facts.names if name), '')
    if any(_AFFIRM.match(plain_caption(name)) for name in facts.names):
        around = ' '.join(facts.around.split())
        for reason, pattern in _CONTEXT:
            match = pattern.search(around)
            if match:
                start = max(0, match.start() - 24)
                return reason, f'{shown} → {around[start:start + 60]}'
    if not _SEARCH.match(shown) and not _HARMLESS.search(shown):
        words = ident_words(facts.ident)
        for reason, pattern in _IDENT:
            if pattern.search(words):
                return reason, shown or words
    return None


def link_risk(url):
    """A link whose address says that opening it already does something."""
    from urllib.parse import urlsplit
    parts = urlsplit(url if '://' in url else 'https://' + url)
    return ('link', f'{parts.hostname}{parts.path}'[:80]) if _LINK.search(parts.path + '?' + parts.query) else None


def key_risk(keys, title='', window_class=''):
    """Classify a key press against the window that will receive it."""
    pressed = {str(key).strip().lower() for key in keys}
    pressed = {{'del': 'delete', 'return': 'enter', 'control': 'ctrl', 'cmd': 'ctrl', 'command': 'ctrl',
                'option': 'alt'}.get(key, key) for key in pressed}
    if 'delete' in pressed and ('shift' in pressed or window_class.lower() in _EXPLORER):
        return 'delete'
    if pressed == {'ctrl', 'd'} and (window_class.lower() in _EXPLORER or _MESSAGING.search(title)):
        return 'delete'
    if 'enter' in pressed and ('ctrl' in pressed or 'alt' in pressed or _MESSAGING.search(title)):
        return 'send'
    if pressed == {'alt', 's'} and _MESSAGING.search(title):
        return 'send'
    return None


def prepare_names():
    """Load the accessibility client on a thread of its own; True when control names can be read.

    comtypes sets up COM for whichever thread imports it first and fails for good on a thread that
    PortAudio has already put into another mode, so this must not run on a shared worker thread.
    """
    ready = []

    def load():
        try:
            from skydive_agent.actions.background_input import _Uia
            if _Uia.client() is None:
                _Uia.unavailable = None  # an earlier attempt may have run on an unsuitable thread
            ready.append(_Uia.client() is not None)
        except Exception:
            pass
    thread = threading.Thread(target=load, name='accessibility', daemon=True)
    thread.start()
    thread.join(10)
    return ready == [True]


def names_ready():
    """Whether control names can be read right now. Never raises."""
    try:
        from skydive_agent.actions.background_input import _Uia
        return _Uia.client() is not None
    except Exception:
        return False


# Button, CheckBox, Hyperlink, ListItem, MenuItem, SplitButton, TabItem, TreeItem
_BUTTONS = (50000, 50002, 50005, 50007, 50011, 50031, 50019, 50024)


def _texts(uia, element, limit=400):
    """Names of everything inside an element, in order, up to `limit` characters."""
    out, size = [], 0
    found = element.FindAll(4, uia.CreateTrueCondition())
    for i in range(min(found.Length, 80)):
        name = str(found.GetElement(i).CurrentName or '').strip()
        if name and name not in out:
            out.append(name)
            size += len(name)
        if size > limit:
            break
    return out, size > limit


def control_facts(uia, element, parent):
    """Facts about a pressable element. The text around it is read only for captions like "OK"."""
    names = [str(element.CurrentName or '').strip()]
    for more in (lambda: str(element.CurrentHelpText or '').strip(), lambda: ' '.join(_texts(uia, element, 60)[0])):
        try:
            text = more()
            if text and text not in names:
                names.append(text)
        except Exception:
            pass
    around = ''
    if any(_AFFIRM.match(plain_caption(name)) for name in names):
        node = parent(uia, element)
        for _ in range(6):
            if node is None:
                break
            texts, crowded = _texts(uia, node)
            title = str(node.CurrentName or '')
            around = ' '.join((title, *texts))
            kind = int(node.CurrentControlType)
            if crowded or kind in (50030, 50032) or sum(len(x) for x in texts) > 60:  # Document, Window
                break
            node = parent(uia, node)
    return Facts(tuple(name for name in names if name), str(element.CurrentAutomationId or ''), around[:1200])


def aside(px, py):
    """The bar replaces this, so that a control under the bar is found instead of the bar."""
    return nullcontext()


def element_at(px, py):
    with aside(px, py):
        return _element_at(px, py)


def _element_at(px, py):
    """(uia, element) under a point. Browsers answer from the previous page first and correct themselves a moment
    later, so there the answer has to repeat itself and to lie under the point."""
    from skydive_agent.actions import background_input as bg
    uia, element = bg._Uia.element_at(px, py)
    if uia is None or 'chrome' not in bg._class_name(bg.window_at(px, py)).lower() and \
            'mozilla' not in bg._class_name(bg.window_at(px, py)).lower():
        return uia, element
    for _ in range(8):
        time.sleep(0.03)
        before, (_, element) = element, bg._Uia.element_at(px, py)
        try:
            box = element.CurrentBoundingRectangle
            if (before is not None and uia.CompareElements(before, element) and box.left <= px <= box.right
                    and box.top <= py <= box.bottom):
                break
        except Exception:
            pass  # the element vanished with the old page
    return uia, element


def element_facts(px, py):
    """Facts about the pressable control under a physical screen point (empty when unknown)."""
    try:
        from skydive_agent.actions.background_input import _Uia
        uia, element = element_at(px, py)
        origin, first = element, ''
        for _ in range(4):
            if element is None:
                break
            name = str(element.CurrentName or '').strip()
            control = int(element.CurrentControlType)
            if control in _BUTTONS:
                facts = control_facts(uia, element, _Uia.parent)
                return facts._replace(names=(*facts.names, first)) if first and first not in facts.names else facts
            first = first or name
            if control in (50004, 50030, 50032, 50033):  # Edit, Document, Window, Pane: not a button
                if control == 50004 or name == first:
                    return Facts()
                break
            element = _Uia.parent(uia, element)
        if not first:
            return Facts()
        return control_facts(uia, origin, _Uia.parent) if _AFFIRM.match(plain_caption(first)) else Facts((first,))
    except Exception:
        return Facts()


def keyboard_window():
    """(title, class) of the window that background typing will reach."""
    try:
        from skydive_agent.actions import background_input as bg
        _, root = bg.engine()._keyboard_target()
        return bg._window_title(root), bg._class_name(root)
    except Exception:
        return '', ''


FIELD = {'root': 0, 'in': None, 'name': ''}  # whether the last click of this program put the cursor into a text field


def note_field(root, inside, name=''):
    FIELD.update(root=root, name=name, **{'in': inside})


class KeyScene:
    """The window that will receive keys: is the cursor in a text field, and which buttons could a key press?"""

    def __init__(self):
        from skydive_agent.actions import background_input as bg
        self.bg = bg
        self.focus, self.root = bg.engine()._keyboard_target()

    def in_field(self):
        """True or False when known, None when Windows does not tell."""
        name = self.bg._class_name(self.focus).lower()
        if 'edit' in name or 'scintilla' in name:
            return True
        if 'button' in name or 'list' in name or 'tree' in name:
            return False
        uia = self.bg._Uia.client()
        if uia is not None and self.bg._root(self.bg.foreground_window()) == self.root:
            try:
                element = uia.GetFocusedElement()
                kind = int(element.CurrentControlType)
                return kind == 50004 or (kind == 50030 and bool(element.CurrentIsKeyboardFocusable)
                                         and _editable(self.bg, element))
            except Exception:
                pass
        return FIELD['in'] if FIELD['root'] == self.root else None

    def searching(self):
        """The cursor was put into a search or address field, where Enter only looks something up."""
        return FIELD['root'] == self.root and bool(FIELD['in']) and bool(_FIND.search(FIELD['name']))

    def in_menu(self):
        """A menu is open in the receiving program, so letters and Enter pick entries of it."""
        bg, tid = self.bg, self.bg._tid(self.root)
        info = bg.GUITHREADINFO()
        info.cbSize = ctypes.sizeof(info)
        if tid and bg._GetGUIThreadInfo(tid, ctypes.byref(info)) and info.flags & 0x14:  # in menu or popup menu mode
            return True
        found, pid = [], bg._pid(self.root)

        def each(hwnd, _):
            hwnd = int(hwnd or 0)
            if bg._pid(hwnd) == pid and ctypes.windll.user32.IsWindowVisible(hwnd) and bg._class_name(hwnd) in _MENUS:
                found.append(hwnd)
            return not found
        bg._EnumWindows(bg.WNDENUMPROC(each), 0)
        return bool(found)

    def menu_entry(self):
        """The highlighted entry of the open menu, or ''."""
        try:
            element = self.bg._Uia.client().GetFocusedElement()
            return str(element.CurrentName or '').strip() if int(element.CurrentControlType) == 50011 else ''
        except Exception:
            return ''

    def risky(self):
        """[(reason, caption, access key)] of the visible buttons in this window."""
        uia, out = self.bg._Uia.client(), []
        if uia is None:
            return out
        wanted = uia.CreateOrCondition(uia.CreatePropertyCondition(30003, 50000),
                                       uia.CreatePropertyCondition(30003, 50005))
        cache = uia.CreateCacheRequest()
        for prop in (30005, 30007, 30011, 30022):
            cache.AddProperty(prop)
        found = uia.ElementFromHandle(self.root).FindAllBuildCache(4, wanted, cache)
        dialog = self.bg._class_name(self.root) == _DIALOG
        around = (' '.join((self.bg._window_title(self.root), *_texts(uia, uia.ElementFromHandle(self.root))[0]))
                  if dialog else '')
        for i in range(min(found.Length, 1500)):
            item = found.GetElement(i)
            if item.CachedIsOffscreen:
                continue
            name = str(item.CachedName or '').strip()
            risk = facts_risk(Facts((name,), str(item.CachedAutomationId or ''), around))
            if risk:
                key = re.search(r'(\w)$', str(item.CachedAccessKey or '')) or re.search(r'\(&?(\w)\)', name)
                out.append((*risk, key[1].lower() if key else ''))
        return out

    def pressed_by_enter(self):
        """Captions of the focused or default button."""
        bg, buttons, names = self.bg, [], []
        if 'button' in bg._class_name(self.focus).lower():
            buttons.append(self.focus)
        if bg._class_name(self.root) == _DIALOG:
            answer = (bg._send(self.root, 0x0400) or 0) & 0xFFFFFFFF  # DM_GETDEFID
            if answer >> 16 == 0x534B:
                item = ctypes.windll.user32.GetDlgItem
                item.restype, item.argtypes = wintypes.HWND, (wintypes.HWND, ctypes.c_int)
                buttons.append(int(item(self.root, answer & 0xFFFF) or 0))
        names = [bg._window_title(hwnd).replace('&', '') for hwnd in buttons if hwnd]
        uia = bg._Uia.client()
        if uia is not None and bg._root(bg.foreground_window()) == self.root:  # inside a web page or a modern app
            element = uia.GetFocusedElement()
            if element and int(element.CurrentControlType) in (50000, 50005, 50011, 50031):
                names.append(str(element.CurrentName or ''))
        return names


def _editable(bg, element):
    pattern = bg._Uia.pattern(element, 10002, 'IUIAutomationValuePattern')
    return pattern is not None and not pattern.CurrentIsReadOnly


class BlankScene:
    """No information about the window, as in tests that only judge titles."""
    def in_field(self): return True
    def in_menu(self): return False
    def menu_entry(self): return ''
    def searching(self): return False
    def risky(self): return []
    def pressed_by_enter(self): return []


def real_scene():
    try:
        return KeyScene()
    except Exception:
        return BlindScene()


class BlindScene(BlankScene):
    """The receiving window cannot be inspected: assume the worst for keys that press or delete."""
    def in_field(self): return None


_ALIASES = {'del': 'delete', 'return': 'enter', 'control': 'ctrl', 'cmd': 'ctrl', 'command': 'ctrl', 'option': 'alt',
            'spacebar': 'space'}


def _pressed(keys):
    """Key names by what they do, so that aliases such as num_enter or ctrl+m count as Enter."""
    names = {_ALIASES.get(name, name) for name in (str(key).strip().lower() for key in keys)}
    try:
        from skydive_agent.actions.windows_executor import resolve_windows_vk
        known = {0x0D: 'enter', 0x2E: 'delete', 0x20: 'space', 0x08: 'backspace', 0x11: 'ctrl', 0x12: 'alt',
                 0x10: 'shift', 0x09: 'tab'}
        names = {known.get(resolve_windows_vk(name, in_combo=len(names) > 1), name) for name in names}
    except Exception:
        pass
    if 'ctrl' in names and names & {'m', 'j'}:
        names = names - {'ctrl', 'm', 'j'} | {'enter'}  # the control codes for a new line
    return names


def keys_risk(names, scene, title, window_class, *, text=''):
    """Risk of keys (or of characters in a dialog) judged by the window that will receive them."""
    reason = key_risk(names, title, window_class)
    what = '+'.join(sorted(names, key=lambda n: (n not in ('ctrl', 'alt', 'shift'), n)))
    where = title[:60] or '当前窗口'
    if reason:
        return reason, f'{what} → {where}'
    if names == {'ctrl', 'v'}:
        return ('move', f'{what} → {where}') if window_class.lower() in _EXPLORER else None
    if (names & {'enter', 'space'} or any(len(name) == 1 for name in names)) and scene.in_menu():
        entry = scene.menu_entry() if names & {'enter', 'space'} else ''
        if entry:
            risk = caption_risk(entry)
            return (risk, f'{what} → {entry[:50]}') if risk else None
        return 'unnamed', f'{what} → 已打开的菜单（{where[:24]}）'
    if 'enter' in names and _TERMINAL.match(window_class):
        return 'command', f'{what} → {where}'
    plain, field = names - {'shift'}, None
    if not text and (plain & {'enter', 'space', 'delete', 'backspace'} or window_class == _DIALOG or 'alt' in names
                     or '#' in names):
        field = scene.in_field()
    elif text:
        field = scene.in_field()
    known = field is False or window_class == _DIALOG or window_class.lower() in _WEB or bool(_MESSAGING.search(title))
    if 'delete' in plain and field is not True and known:
        return 'delete', f'{what} → {where}'
    if ((plain == {'backspace'} or '#' in names) and field is not True
            and (_MESSAGING.search(title) or window_class.lower() in _WEB)):
        return 'delete', f'{what} → {where}'
    if 'enter' in plain or plain == {'space'}:
        for name in scene.pressed_by_enter():
            risk = facts_risk(Facts((name,)))
            if risk:
                return risk[0], f'{what} → {risk[1]}'
        for reason, name, _ in scene.risky():
            # in a form, Enter does what its button does
            if field is not True or 'enter' in plain and reason in ('send', 'pay'):
                return reason, f'{what} → {name[:50]}（{where[:24]}）'
        if window_class.lower() in _WEB and ('enter' in plain or field is not True) and not scene.searching():
            return 'enter', f'{what} → {where}'
    letters = {n for n in names if len(n) == 1} | set(text.lower())
    if letters and ('alt' in names or (window_class == _DIALOG and field is not True)):
        for reason, name, access in scene.risky():
            if access and access in letters:
                return reason, f'{what or text[:10]} → {name[:50]}'
    return None


def risk_of(cmd, point, *, caption=element_facts, window=keyboard_window, scene=None):
    """Return (reason key, short description of the target) or None for an ordinary action."""
    verb, args = cmd.verb.lower(), cmd.args

    def at(x, y):
        facts = caption(*point(x, y))
        return facts_risk(Facts((facts,)) if isinstance(facts, str) else facts)
    if verb in ('click', 'double_click'):
        return at(args['x'], args['y'])
    if verb == 'drag':  # pressing and letting go on one button is a click too
        return at(args['x1'], args['y1']) or at(args['x2'], args['y2'])

    def view():
        return scene() if scene else real_scene() if window is keyboard_window else BlankScene()
    if verb in ('press', 'hotkey'):
        names = _pressed(args.get('keys') or ())
        if (not names & {'enter', 'space', 'delete', 'backspace', 'alt', '#'}
                and names not in ({'ctrl', 'd'}, {'ctrl', 'v'})
                and not (len(names) == 1 and len(next(iter(names))) == 1)):
            return None
        title, window_class = window()
        return keys_risk(names, view(), title, window_class)
    if verb == 'type':
        text = str(args.get('text', ''))
        title, window_class = '', ''
        tabbed = re.search(r'\t[^\S\n]*[ \n]', text)  # Tab may leave the field; what follows can press a button
        if '\n' in text or tabbed or re.search(r'[A-Za-z0-9#]', text):  # only these can be access keys or shortcuts
            title, window_class = window()
        if '\n' in text or tabbed:
            eyes = view()
            if tabbed:
                eyes = _outside(eyes)
            return keys_risk({'enter'}, eyes, title, window_class)
        if text and (window_class == _DIALOG or (text.strip() == '#' and _MESSAGING.search(title))):
            return keys_risk({text.strip()} if len(text.strip()) == 1 else set(), view(), title, window_class,
                             text=text)
    return None


def _outside(scene):
    scene.in_field = lambda: None
    return scene


YES = re.compile(r'^(?:好的?|可以|确认|确定|允许|同意|是的?|继续|发吧|没问题|行|yes|yeah|ok(?:ay)?|confirm|allow|goahead|continue|doit)[吧啊的了]?$', re.I)
NO = re.compile(r'^(?:不|不要|不行|不用|不可以|不同意|不允许|别|取消|算了|停|停止|停下|先别|no|nope|cancel|deny|stop|don.t)[吧啊的了发做]*$', re.I)


def spoken_answer(phrase):
    """True, False, or None if the words are not a plain yes or no."""
    text = re.sub(r'[\s,，。.!！?？、~]+', '', str(phrase))
    if NO.fullmatch(text):
        return False
    return True if YES.fullmatch(text) else None


class Activity:
    """Detect the user's own mouse and keyboard. Background actions leave these counters alone."""

    IDLE_S = 0.9
    own_stamp = None  # time of the last key this program pressed itself, as Windows recorded it

    @classmethod
    def press_own_key(cls, key, scan=0):
        """A real key press that must not be taken for the user's."""
        for up in (0, 2):
            ctypes.windll.user32.keybd_event(key, scan, up, 0)
        time.sleep(0.03)
        cls.own_stamp = cls._win32_probe()[0]

    def __init__(self, *, probe=None, own_foreground=None, same_window=None, clock=time.monotonic):
        self._probe = probe or self._win32_probe
        self._same_window = same_window or self._working_window_in_front
        self._changed = False
        self._own = own_foreground or self._win32_own_foreground
        self._clock = clock
        self._last = None
        self._active_at = None

    @staticmethod
    def _win32_probe():
        class LastInput(ctypes.Structure):
            _fields_ = [('cbSize', wintypes.UINT), ('dwTime', wintypes.DWORD)]
        info, spot = LastInput(ctypes.sizeof(LastInput), 0), wintypes.POINT()
        ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info))
        ctypes.windll.user32.GetCursorPos(ctypes.byref(spot))
        return info.dwTime, spot.x, spot.y

    @staticmethod
    def _win32_own_foreground():
        user32 = ctypes.windll.user32
        user32.GetForegroundWindow.restype = wintypes.HWND
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(wintypes.HWND(user32.GetForegroundWindow()), ctypes.byref(pid))
        return pid.value == os.getpid()

    def poll(self):
        """True while the user is moving the mouse or typing in another app."""
        now = self._clock()
        stamp, x, y = self._probe()
        previous, self._last = self._last, (stamp, x, y)
        if previous is not None and previous[0] != stamp:
            moved = abs(x - previous[1]) + abs(y - previous[2]) > 3
            if stamp == Activity.own_stamp and not moved:
                return self._active_at is not None and now - self._active_at < self.IDLE_S
            # Typing to Skydive itself is steering, not taking the controls back.
            if moved or not self._own():
                self._active_at = now
                self._changed |= not moved
        return self._active_at is not None and now - self._active_at < self.IDLE_S

    def disturbed(self):
        """True once after the user clicked or typed in the window the task is working in."""
        changed, self._changed = self._changed, False
        return changed and self._same_window()

    @staticmethod
    def _working_window_in_front():
        try:
            from skydive_agent.actions import background_input as bg
            root = bg.engine()._last_root
            return not root or bg._root(bg.foreground_window()) == root
        except Exception:
            return True
