"""Recognize complete, explicit voice handoffs. A rejection is never a planner task."""
from dataclasses import dataclass
import re


@dataclass(frozen=True)
class Handoff:
    mode: str
    target: str = ''
    text: str = ''


REJECT = Handoff('reject')
_ALIASES = {'dsh': 'dsh', '当前会话': 'dsh', '你自己': 'dsh', '当前ai': 'current',
            'chatgpt': 'chatgpt', 'claude': 'claude', 'gemini': 'gemini',
            'deepseek': 'deepseek', 'copilot': 'copilot'}
_TARGET = r'(?:d *s *h|当前会话|你自己|当前 *a *i|chat *gpt|claude|gemini|deep *seek|co *pilot)'
_COMMAND = re.compile(
    rf'^(?:请 *|please +)?(?:(?:发送给|发给|send +to +) *(?P<send>{_TARGET})(?![a-z0-9_])'
    rf'|在 *(?P<draft>{_TARGET}) *输入|type +in +(?P<type>{_TARGET})(?![a-z0-9_]))', re.I)
_INTENT = re.compile(r'发给|发送给|交给|递给|send\s+to\b|type\s+in\b', re.I)
_AI = re.compile(_TARGET + r'|人工智能|\bAI\b', re.I)
_ACTION = re.compile(r'发|输入|交给|提交|转给|写入|告诉|提问|问一下|send|submit|type|write|ask', re.I)
_CONTROL = re.compile(r'[\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]')
_AMBIGUOUS = re.compile(r'(?:还是|或者|或是|以及|和|或|、|\b(?:and|or)\b)\s*' + _TARGET +
                        r'|[?？]|(?:吗|么|呢)[。！!\s]*$|算了|先别|别发|不要发|不用发|取消发送|不发了|'
                        r'\b(?:do not send|don[’\']t send|never mind|cancel|instead)\b', re.I)


def parse_handoff(phrase: str) -> Handoff | None:
    phrase = phrase.strip(' ')
    match = _COMMAND.match(phrase)
    if not match:
        if _INTENT.search(phrase) or (_AI.search(phrase) and _ACTION.search(phrase)):
            return REJECT
        return None
    remainder = phrase[match.end():].lstrip(' ')
    # A colon makes all subsequent text a literal message. ASR often omits
    # punctuation; without that boundary, do not interpret questions/corrections as consent.
    if not remainder.startswith((':','：')) and _AMBIGUOUS.search(remainder):
        return REJECT
    text = (remainder[1:] if remainder.startswith((':','：',',','，')) else remainder).strip(' ')
    if (_CONTROL.search(phrase) or not text.strip(' 。.!！?？…、，,;；') or len(text) > 2000
            or text.lstrip().startswith(('/', '／'))):
        return REJECT
    alias = match['send'] or match['draft'] or match['type']
    return Handoff('send' if match['send'] else 'draft', _ALIASES[alias.replace(' ', '').lower()], text)


def mentions_ai(phrase: str) -> bool:
    """Whether a rejected phrase names an AI chat, as opposed to an ordinary "send it to someone"."""
    return _AI.search(phrase) is not None
