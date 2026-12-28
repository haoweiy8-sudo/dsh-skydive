"""User settings and local memory for DSH Skydive.

Everything is plain JSON under ``%USERPROFILE%\\.dsh\\skydive``. No key, token, screenshot,
audio or chat handoff text is ever written here.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, fields, replace
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import time

MODEL_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,159}')
_CONTROL = re.compile(r'[\x00-\x08\x0b-\x1f\x7f]')
MODIFIERS = {'ctrl': 0x2, 'alt': 0x1, 'shift': 0x4, 'win': 0x8}
_KEYS = {'space': 0x20, 'tab': 0x09, 'enter': 0x0D, 'insert': 0x2D, 'home': 0x24, 'end': 0x23,
         'pageup': 0x21, 'pagedown': 0x22, 'pause': 0x13, '`': 0xC0}


def home() -> Path:
    override = os.environ.get('DSH_SKYDIVE_HOME')
    return Path(override) if override else Path.home() / '.dsh' / 'skydive'


def parse_hotkey(text):
    """Return (modifiers, virtual key), None for a disabled shortcut. Raises ValueError otherwise."""
    text = str(text).strip().lower()
    if not text:
        return None
    parts = [part.strip() for part in text.split('+')]
    *mods, key = parts
    if not mods or len(set(mods)) != len(mods) or any(mod not in MODIFIERS for mod in mods):
        raise ValueError('hotkey')
    if set(mods) == {'shift'}:
        raise ValueError('hotkey')  # Shift+letter is ordinary typing
    if re.fullmatch(r'f(?:[1-9]|1[0-9]|2[0-4])', key):
        code = 0x6F + int(key[1:])
    elif re.fullmatch(r'[a-z0-9]', key):
        code = ord(key.upper())
    elif key in _KEYS:
        code = _KEYS[key]
    else:
        raise ValueError('hotkey')
    return sum(MODIFIERS[mod] for mod in mods), code


ACTION_SPEEDS = ('deliberate', 'balanced', 'fast')
MODEL_SPEEDS = ('standard', 'fast')
# Extra pause before each on-screen action, and how long the screen may settle afterwards.
PACE = {'deliberate': (0.55, 500), 'balanced': (0.12, 220), 'fast': (0.0, 120)}


@dataclass(frozen=True)
class Settings:
    model: str = 'deepseek-flash'
    actionSpeed: str = 'balanced'
    modelSpeed: str = 'fast'
    hotkey: str = 'ctrl+alt+d'  # Ctrl+Space belongs to Chinese input methods
    instructions: str = ''
    memory: bool = True
    confirm: bool = True
    yieldToUser: bool = True
    early: bool = True
    keepFocus: bool = True  # typing stays in the bar while a task runs
    usagePause: int = 200_000  # thousand tokens before a task stops and asks; 0 means no limit
    promptBook: bool = True  # write briefs and prompts the way of the user's handbook
    autoClose: bool = False  # the bar closes itself when everything is done
    noteText: str = '#14181f'  # on-screen reply/label colours, changeable by asking
    noteBg: str = '#ffffff'

    @property
    def pace(self):
        return PACE[self.actionSpeed][0]

    @property
    def settle_ms(self):
        return PACE[self.actionSpeed][1]


def _valid(name, value):
    if name == 'model':
        return isinstance(value, str) and MODEL_ID.fullmatch(value) is not None
    if name == 'actionSpeed':
        return value in ACTION_SPEEDS
    if name == 'modelSpeed':
        return value in MODEL_SPEEDS
    if name == 'hotkey':
        if not isinstance(value, str):
            return False
        try:
            parse_hotkey(value)
            return True
        except ValueError:
            return False
    if name == 'instructions':
        return isinstance(value, str) and len(value) <= 2000 and not _CONTROL.search(value)
    if name in ('noteText', 'noteBg'):
        return isinstance(value, str) and re.fullmatch(r'#[0-9a-fA-F]{6}', value) is not None
    if name == 'usagePause':
        return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 1_000_000
    return isinstance(value, bool)


def clean(raw) -> Settings:
    """Keep every valid field and fall back to the default for each invalid one."""
    values = {}
    if isinstance(raw, dict):
        for field in fields(Settings):
            if field.name in raw and _valid(field.name, raw[field.name]):
                values[field.name] = raw[field.name]
    return Settings(**values)


def changed(current: Settings, **values) -> Settings:
    """Strict variant for the settings window: an invalid value raises ValueError with its name."""
    for name, value in values.items():
        if not _valid(name, value):
            raise ValueError(name)
    return replace(current, **values)


def _read(path):
    try:
        return json.loads(path.read_text('utf-8'))
    except (OSError, ValueError):
        return None


def _write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix='.tmp')
    try:
        with os.fdopen(handle, 'w', encoding='utf-8', newline='\n') as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def load_settings() -> Settings:
    return clean(_read(home() / 'settings.json'))


def save_settings(settings: Settings):
    _write(home() / 'settings.json', asdict(settings))


def load_place():
    """What the bar remembers about itself: {'middle': x, 'top': y, 'intro': True}, whatever of it is known."""
    raw = _read(home() / 'bar.json')
    raw = raw if isinstance(raw, dict) else {}
    place = {key: raw[key] for key in ('middle', 'top') if type(raw.get(key)) is int and 0 <= raw[key] <= 20_000}
    return {**(place if len(place) == 2 else {}), 'intro': raw.get('intro') is True}


def save_place(**values):
    try:
        _write(home() / 'bar.json', {**load_place(), **values})
    except OSError:
        pass  # it opens at the usual place next time


REMEMBER = re.compile(r'^(?:请|帮我|麻烦)*(?:记住|记一下|remember(?: that)?)[\s:：,，]*(?P<fact>.{2,200})$', re.I | re.S)
FORGET = re.compile(r'^(?:请|帮我|麻烦)*(?:(?:重置|清空|清除|忘掉|删除)(?:你的|所有|全部|这些)*记忆|忘掉(?:所有|全部|一切)'
                    r'|(?:please )?(?:reset|clear|forget)(?: all| your| my)* memor(?:y|ies))[\s。.!！]*$', re.I)


class Memory:
    """A short local digest: explicit facts plus recent task outcomes. Text only."""

    MAX_FACTS = 30
    MAX_TASKS = 20

    def __init__(self, path=None):
        self._path = path
        self._lock = threading.Lock()

    @property
    def path(self):
        return self._path or home() / 'memory.json'

    def _load(self):
        raw = _read(self.path)
        raw = raw if isinstance(raw, dict) else {}
        facts, tasks = (raw.get(key) if isinstance(raw.get(key), list) else [] for key in ('facts', 'tasks'))
        facts = [f for f in facts if isinstance(f, str) and f.strip()]
        tasks = [t for t in tasks if isinstance(t, dict) and isinstance(t.get('goal'), str)]
        return facts[-self.MAX_FACTS:], tasks[-self.MAX_TASKS:]

    def _save(self, facts, tasks):
        _write(self.path, {'facts': facts[-self.MAX_FACTS:], 'tasks': tasks[-self.MAX_TASKS:]})

    @staticmethod
    def _line(text, limit):
        return re.sub(r'\s+', ' ', str(text)).strip()[:limit]

    def remember(self, fact):
        with self._lock:
            facts, tasks = self._load()
            fact = self._line(fact, 200)
            if fact:
                self._save([f for f in facts if f != fact] + [fact], tasks)

    def record(self, goal, result):
        with self._lock:
            facts, tasks = self._load()
            self._save(facts, tasks + [{'time': time.strftime('%Y-%m-%d %H:%M'), 'goal': self._line(goal, 200),
                                        'result': self._line(result, 200)}])

    def reset(self):
        with self._lock:
            for path in (self.path, self.task_path):
                path.unlink(missing_ok=True)

    # -- the task that is not finished yet --
    @property
    def task_path(self):
        return self.path.with_name('task.json')

    def keep_task(self, goal, brief, notes):
        with self._lock:
            _write(self.task_path, {'time': time.time(), 'goal': str(goal)[:1500], 'brief': brief,
                                    'notes': list(notes)})

    def drop_task(self):
        with self._lock:
            self.task_path.unlink(missing_ok=True)

    def last_task(self, days=7):
        """(goal, notes, brief) of a task that was broken off in the last days, or None."""
        raw = _read(self.task_path)
        if not isinstance(raw, dict) or not isinstance(raw.get('goal'), str) or not raw['goal'].strip() \
                or not isinstance(raw.get('time'), (int, float)) or not 0 <= time.time() - raw['time'] < days * 86400:
            return None
        notes = raw.get('notes') if isinstance(raw.get('notes'), list) else []
        brief = raw.get('brief')
        return (raw['goal'][:1500], [n[:330] for n in notes if isinstance(n, str)][-60:],
                brief[:600] if isinstance(brief, str) else '')

    def digest(self):
        facts, tasks = self._load()
        lines = [f'- {f}' for f in facts]
        lines += [f"- [{t.get('time', '')}] {self._line(t['goal'], 120)} => {self._line(t.get('result', ''), 120)}"
                  for t in tasks[-8:]]
        return '\n'.join(lines)
