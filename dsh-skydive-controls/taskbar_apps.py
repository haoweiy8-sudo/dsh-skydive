"""Launch only shortcuts pinned by the user to the Windows taskbar.

The voice/model text selects a name; it never supplies a path or shell arguments.
Shortcut files are discovered from the current user's pinned TaskBar folder, so
new pins become available without editing a hard-coded allowlist.
"""
from dataclasses import dataclass
import os
from pathlib import Path
import unicodedata


def spoken_key(text):
    text = unicodedata.normalize('NFKC', str(text)).strip().casefold()
    if text.endswith('.lnk'):
        text = text[:-4]
    return ''.join(ch for ch in text if ch.isalnum())


# Friendly spoken names for common shortcuts. The shortcut stems themselves are
# always accepted too, so other pinned applications work without an entry here.
FRIENDLY_NAMES = {
    'dshnext': ('dsh', 'dshnext', 'deepseekharness'),
    'fileexplorer': ('文件资源管理器', '资源管理器', '文件管理器', '此电脑', '我的电脑', 'explorer', 'files'),
    'microsoftedge': ('edge', 'edge浏览器', '微软浏览器', '浏览器', 'microsoftedge'),
    'gemini': ('gemini', '谷歌gemini', '双子座'),
    '微信': ('微信', 'wechat', 'weixin'),
    'weixin': ('微信', 'wechat', 'weixin'),
    'wechat': ('微信', 'wechat', 'weixin'),
}


@dataclass(frozen=True)
class PinnedApp:
    name: str
    path: str
    keys: frozenset


class TaskbarApps:
    def __init__(self, folder=None):
        self.folder = Path(folder) if folder is not None else self.default_folder()
        self.entries = ()
        self.refresh()

    @staticmethod
    def default_folder():
        base = os.environ.get('APPDATA')
        if not base:
            return None
        return (Path(base) / 'Microsoft' / 'Internet Explorer' / 'Quick Launch'
                / 'User Pinned' / 'TaskBar')

    def refresh(self):
        found = []
        if self.folder is not None:
            try:
                for item in self.folder.iterdir():
                    if item.suffix.casefold() != '.lnk' or not item.is_file():
                        continue
                    stem = item.stem
                    if not stem.strip():
                        continue
                    keys = {spoken_key(stem)} if spoken_key(stem) else set()
                    keys.update(spoken_key(alias) for alias in FRIENDLY_NAMES.get(spoken_key(stem), ()))
                    found.append(PinnedApp(stem, str(item.resolve()), frozenset(k for k in keys if k)))
            except OSError:
                pass
        self.entries = tuple(sorted(found, key=lambda entry: entry.name.casefold()))
        return self.entries

    def resolve(self, text):
        key = spoken_key(text)
        if not key:
            return None
        matches = [entry for entry in self.entries if key in entry.keys]
        return matches[0] if len(matches) == 1 else None

    def launch(self, entry):
        # Launch the pinned shortcut itself, preserving the user's normal profile
        # arguments. Recheck membership immediately before handing it to ShellExecute.
        if entry not in self.entries or not entry.path.casefold().endswith('.lnk'):
            raise ValueError('Application is not pinned to the taskbar')
        os.startfile(entry.path)
